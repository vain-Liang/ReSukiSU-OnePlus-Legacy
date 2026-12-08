"""Experimental Linux compile; a successful compile is not device validation."""
import argparse
import datetime
import os
import pathlib
import re
import shlex
import shutil
import subprocess
from kernel_release import SUFFIX, branded_release
from resukisu_source import resolve as resolve_resukisu
from toolchain import configure, configure_legacy_linker
from prepare_protocol import prepare
from module_trust import install as install_module_trust, verify_embedded
from project import ROOT, PATCHES, device, run, save, sha256
from nova_hooks import apply as apply_nova_hooks
from nova_compat import apply as apply_nova_compat

def checkout(repo, commit, dest, shallow=True):
    run("git", "init", "--quiet", dest)
    run("git", "remote", "add", "origin", "https://github.com/" + repo + ".git", cwd=dest)
    command = ["git", "fetch", "--no-tags"]
    if shallow:
        command += ["--depth=1"]
    run(*command, "origin", commit, cwd=dest)
    run("git", "checkout", "--detach", "FETCH_HEAD", cwd=dest)
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()
    if actual != commit:
        raise ValueError("Source commit mismatch")

def build(name, config=None, rom='coloros', diagnostics_only=False, abi_type_diagnostics=False):
    if os.name != "posix":
        raise RuntimeError("Build on Linux (GitHub Actions or WSL)")
    data = device(name)
    is_nova = name == "oneplus-9rt"
    if is_nova:
        root_source = data["sukisu_nova"]
        root_source_selection = {"mode": "pinned", "ref": root_source["branch"]}
    else:
        data["resukisu"], root_source_selection = resolve_resukisu(data["resukisu"])
        root_source = data["resukisu"]
    print("Root source:", root_source["repository"], root_source["commit"], flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            label = "SukiSU Nova" if is_nova else "ReSukiSU"
            summary.write(label + ": [" + root_source["commit"] + "](https://github.com/" + root_source["repository"] + "/commit/" + root_source["commit"] + ")\n\n")
    firmware = data["firmware"][rom]
    compiler_lock = configure(data["platform"])
    stock_config = config is None
    if config is None:
        if not firmware.get("config"):
            raise RuntimeError("No verified stock config for " + name + "/" + rom)
        config = ROOT / firmware["config"]
        if sha256(config) != firmware["config_sha256"]:
            raise ValueError("Registered stock config checksum mismatch")
    for program in ("git", "make", "clang", "ld.lld", "aarch64-linux-gnu-gcc", "arm-linux-gnueabi-gcc"):
        if not shutil.which(program):
            raise RuntimeError("Missing build dependency: " + program)
    work = ROOT / ".work" / (name + "-" + rom)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=False)
    source, output = work / "kernel" / ("msm-" + ".".join(data["kernel"]["version"].split(".")[:2])), work / "obj"
    checkout(data["kernel"]["repository"], data["kernel"]["commit"], source)
    modules = work / "modules"
    checkout(data["vendor"]["repository"], data["vendor"]["commit"], modules)
    vendor_patch = ROOT / "patches" / ("vendor-" + {"oneplus-7-pro": "oneplus-7", "oneplus-7t": "oneplus-7", "oneplus-7t-pro": "oneplus-7", "oneplus-8-pro": "oneplus-8", "oneplus-9-pro": "oneplus-9"}.get(name, name) + ".patch")
    if vendor_patch.exists():
        run("git", "apply", "--check", vendor_patch, cwd=modules)
        run("git", "apply", vendor_patch, cwd=modules)
    module_trust = install_module_trust(firmware, source)
    protocol = prepare(modules, data) if data["platform"] != "sm8150" else None
    if data["platform"] == "sm8150" and (modules / "vendor/oplus/kernel/network/data_module").exists():
        raise ValueError("SM8150 source unexpectedly contains a protobuf data module")
    (work / "vendor").symlink_to(modules / "vendor", target_is_directory=True)
    overlay = modules / "kernel" / source.name
    for item in overlay.rglob("*"):
        if item.is_dir() and not item.is_symlink():
            continue
        target = source / item.relative_to(overlay)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            if item.is_symlink() and target.is_symlink() and os.readlink(item) == os.readlink(target):
                continue
            if not item.is_symlink() and not target.is_symlink() and sha256(item) == sha256(target):
                continue
            raise RuntimeError("Vendor overlay conflicts with kernel source: " + str(target))
        if item.is_symlink():
            target.symlink_to(os.readlink(item))
        else:
            shutil.copyfile(item, target)
    baseline_source = None
    if abi_type_diagnostics:
        if name != "oneplus-9rt" or not stock_config:
            raise RuntimeError("ABI type diagnostics require the registered OnePlus 9RT stock config")
        baseline_source = source.with_name(source.name + "-stock-baseline")
        if baseline_source.exists():
            shutil.rmtree(baseline_source)
        shutil.copytree(source, baseline_source, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", ".repo"))
        print("Captured pristine kernel + vendor-overlay baseline:", baseline_source, flush=True)
    susfs_patch_files = []
    if is_nova:
        for relative in (
            "fs/susfs.c",
            "include/linux/susfs.h",
            "include/linux/susfs_def.h",
        ):
            origin = ROOT / "patches" / "susfs-v2.3.0" / relative
            destination = source / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                raise RuntimeError("SUSFS destination already exists: " + str(destination))
            shutil.copyfile(origin, destination)
        susfs_patch_files = [
            ROOT / "patches/susfs-v2.3.0/core-build.patch",
            ROOT / "patches/susfs-v2.3.0/kernel-5.4-fs.patch",
            ROOT / "patches/susfs-v2.3.0/kernel-5.4-mm-security.patch",
        ]
        for susfs_patch in susfs_patch_files:
            run("git", "apply", "--check", susfs_patch, cwd=source)
            run("git", "apply", susfs_patch, cwd=source)

        # These three small edits are applied by exact source anchors because
        # the SUSFS patch series changes nearby include and line offsets.
        stat_path = source / "fs/stat.c"
        stat_text = stat_path.read_text(encoding="utf-8")
        if '#include "internal.h"' not in stat_text:
            anchor = "#include <asm/unistd.h>\n"
            if anchor not in stat_text:
                raise RuntimeError("Cannot locate fs/stat.c internal.h insertion point")
            stat_text = stat_text.replace(anchor, anchor + '#include "internal.h"\n', 1)
            stat_path.write_text(stat_text, encoding="utf-8")

    patch = ROOT / "patches" / (PATCHES[name] + ".patch")
    run("git", "apply", "--check", patch, cwd=source)
    run("git", "apply", patch, cwd=source)
    if is_nova:
        apply_nova_hooks(source)
    compat_patch = ROOT / "patches" / ("compat-" + data["platform"] + ".patch")
    if compat_patch.exists():
        run("git", "apply", "--check", compat_patch, cwd=source)
        run("git", "apply", compat_patch, cwd=source)
    if is_nova:
        checkout(root_source["repository"], root_source["commit"], source / "SukiSU-Nova")
        apply_nova_compat(source / "SukiSU-Nova" / "kernel")
        driver_link = "../SukiSU-Nova/kernel"
    else:
        checkout(root_source["repository"], root_source["commit"], source / "KernelSU", False)
        driver_link = "../KernelSU/kernel"
    (source / "drivers/kernelsu").symlink_to(driver_link, target_is_directory=True)
    for path, addition in (
        ("drivers/Makefile", "\nobj-$(CONFIG_KSU) += kernelsu/\n"),
        ("drivers/Kconfig", '\nsource "drivers/kernelsu/Kconfig"\n'),
    ):
        with (source / path).open("a", encoding="utf-8") as stream:
            stream.write(addition)
    output.mkdir()
    env = dict(os.environ, ARCH="arm64", SUBARCH="arm64")
    source_epoch = int(subprocess.check_output(["git", "show", "-s", "--format=%ct", "HEAD"], cwd=source, text=True).strip())
    build_timestamp = datetime.datetime.fromtimestamp(source_epoch, datetime.timezone.utc).strftime("%a %b %d %H:%M:%S UTC %Y")
    env.update({"SOURCE_DATE_EPOCH": str(source_epoch), "KBUILD_BUILD_TIMESTAMP": build_timestamp,
                "KBUILD_BUILD_USER": "android-builder", "KBUILD_BUILD_HOST": "reproducible-build",
                "KBUILD_BUILD_VERSION": "1"})
    native_features = {}
    if data["platform"] in ("sm8150", "sm8250"):
        # Android normally exports these variables to every recursive make.
        # Reading the include in the top-level make alone does not export them.
        feature_file = source / "oplus_native_features.mk"
        for line in feature_file.read_text().splitlines():
            match = re.fullmatch(r"([A-Z][A-Z0-9_]*)=(.*)", line.strip())
            if match:
                native_features[match[1]] = match[2]
        if not native_features:
            raise ValueError("Official native feature assignments are missing")
        env.update(native_features)
    linker_lock = None
    if data["platform"] == "sm8150":
        linker, linker_lock = configure_legacy_linker()
        env["PATH"] = os.environ["PATH"]
    else:
        linker = "aarch64-linux-gnu-ld" if data["platform"] == "sm8250" else "ld.lld"
    # Versioned stock modules retain their CRC and signature checks.
    stock_release = firmware.get("kernel_release")
    release = branded_release(stock_release)
    if release:
        if not release.startswith(data["kernel"]["version"]):
            raise RuntimeError("Stock kernel version differs from source baseline")
        (source / ".scmversion").write_text("", encoding="utf-8")
        if baseline_source is not None:
            (baseline_source / ".scmversion").write_text("", encoding="utf-8")

    options = ["make", "-C", str(source), "O=" + str(output), "ARCH=arm64",
               "CC=clang", "LD=" + linker, "AR=llvm-ar", "NM=llvm-nm",
               "OBJCOPY=" + ("aarch64-linux-gnu-objcopy" if data["platform"] in ("sm8150", "sm8250") else "llvm-objcopy"), "OBJDUMP=llvm-objdump", "STRIP=llvm-strip",
               "CLANG_TRIPLE=aarch64-linux-gnu-", "CROSS_COMPILE=aarch64-linux-gnu-",
               "CROSS_COMPILE_ARM32=arm-linux-gnueabi-"]
    options += ["OPLUS_FEATURE_SECURE_GUARD=" + ("yes" if data["platform"] in ("sm8150", "sm8250") else "no"), "OPLUS_FEATURE_SECURE_ROOTGUARD=no",
                "OPLUS_FEATURE_SECURE_MOUNTGUARD=no", "OPLUS_FEATURE_SECURE_EXECGUARD=no",
                "OPLUS_FEATURE_SECURE_KEYINTERFACESGUARD=no"]
    stock_abi_header = ROOT / "configs/sm8150-stock-abi.h" if data["platform"] == "sm8150" else None
    if data["platform"] in ("sm8150", "sm8250"):
        cflags = "-gdwarf-4"
        if stock_abi_header:
            # Old Kbuild compiler probes run before kernel include directories
            # are available, so this must be an absolute forced include.
            cflags += " -include " + str(stock_abi_header)
        options += ["KCFLAGS=" + cflags, "BRAND_SHOW_FLAG=oneplus"]
    if config:
        shutil.copyfile(config, output / ".config")
    else:
        target = data["kernel"]["defconfig"]
        if data["platform"] == "sm8350":
            target = "vendor/lahaina-qgki_defconfig"
            run("bash", "scripts/gki/generate_defconfig.sh", target, cwd=source, env=env)
        run(*options, target, env=env)
    translations = {}
    if data["platform"] == "sm8150":
        # The released 4.14 sources renamed these stock OPPO Kconfig symbols.
        renamed = ("FG_IO_OPT", "MEM_MONITOR", "NFC", "MOTOR", "HANS", "ARCH_FILE",
                   "COMMON_SOFT", "DEVICE_IFNO", "HEALTHINFO", "JANK_INFO")
        stock_values = dict(line.split("=", 1) for line in (output / ".config").read_text().splitlines()
                            if line.startswith("CONFIG_") and "=" in line)
        with (output / ".config").open("a") as stream:
            for suffix in renamed:
                old, new = "CONFIG_OPPO_" + suffix, "CONFIG_OPLUS_" + suffix
                if old in stock_values:
                    translations[old] = new
                    stream.write(new + "=" + stock_values[old] + "\n")
            # This new vendor default is absent from every target stock kernel.
            stream.write("# CONFIG_TOUCHPANEL_NT_PEN_SUPPORT is not set\n")
        env["TARGET_BUILD_VARIANT"] = "user"
    if data["platform"] == "sm8350":
        stock_lines = (output / ".config").read_text().splitlines()
        for line in stock_lines:
            if line.startswith("CONFIG_OPPO_FINGERPRINT") and "=" in line:
                key, value = line.split("=", 1)
                translations[key] = key.replace("CONFIG_OPPO_", "CONFIG_OPLUS_", 1)
                with (output / ".config").open("a") as stream:
                    stream.write(translations[key] + "=" + value + "\n")
    fragment_name = "sukisu-nova.config" if is_nova else "resukisu.config"
    fragment = (ROOT / "configs" / fragment_name).read_text(encoding="utf-8")
    with (output / ".config").open("a", encoding="utf-8") as stream:
        stream.write("\n" + fragment)
        if module_trust:
            stream.write('CONFIG_SYSTEM_TRUSTED_KEYS="certs/stock-trusted.pem"\n')
        if release:
            stream.write('CONFIG_LOCALVERSION="' + release[len(data["kernel"]["version"]):] + '"\n')
            stream.write("# CONFIG_LOCALVERSION_AUTO is not set\n")

    run(*options, "olddefconfig", env=env)
    final_config = (output / ".config").read_text()
    if data["platform"] == "sm8150":
        for old, value in stock_values.items():
            if old in ("CONFIG_LOCALVERSION", "CONFIG_SYSTEM_TRUSTED_KEYS"):
                continue
            new = translations.get(old, old)
            if new + "=" + value not in final_config.splitlines():
                raise RuntimeError("Kconfig changed stock option: " + new)
        if "CONFIG_TOUCHPANEL_NT_PEN_SUPPORT=y" in final_config.splitlines():
            raise RuntimeError("Unexpected non-stock stylus support enabled")
    required = ["CONFIG_KSU=y", "CONFIG_KALLSYMS_ALL=y", "CONFIG_MODVERSIONS=y"]
    if is_nova:
        required += [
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
        ]
        if "CONFIG_KSU_MANUAL_HOOK=y" in final_config.splitlines():
            raise RuntimeError("Legacy CONFIG_KSU_MANUAL_HOOK must not be enabled for SukiSU Nova builtin")
        if "CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER=y" in final_config.splitlines():
            raise RuntimeError("SUSFS v2.3.0 reference core does not implement the Nova priority UID filter API")
    else:
        required.append("CONFIG_KSU_MANUAL_HOOK=y")
    for option in required:
        if option not in final_config.splitlines():
            raise RuntimeError("Kconfig dropped required option: " + option)
    if abi_type_diagnostics:
        from abi_type_diagnostics import capture
        diagnostic_root = ROOT / "out" / name / rom / "abi-type-diagnostics"
        if diagnostic_root.exists():
            shutil.rmtree(diagnostic_root)
        diagnostic_root.mkdir(parents=True)
        baseline_output = work / "obj-stock-baseline"
        baseline_output.mkdir()
        shutil.copyfile(config, baseline_output / ".config")
        baseline_options = list(options)
        baseline_options[baseline_options.index("-C") + 1] = str(baseline_source)
        baseline_options = [
            ("O=" + str(baseline_output)) if item.startswith("O=") else item
            for item in baseline_options
        ]
        run(*baseline_options, "olddefconfig", env=env)
        capture("stock", baseline_source, baseline_output, baseline_options, env,
                diagnostic_root / "stock")
        capture("patched", source, output, options, env, diagnostic_root / "patched")
        report = {
            "device": name, "os": rom, "kernel": data["kernel"], "vendor": data["vendor"],
            "stock_config_sha256": sha256(config), "compiler_lock": compiler_lock,
            "target_translation_unit": "fs/statfs.c",
            "symbols": ["vfs_get_fsid", "vfs_statfs"],
            "artifacts": {
                label: {
                    "genksyms_input_sha256": sha256(diagnostic_root / label / "fs/statfs.genksyms.i"),
                    "symtypes_sha256": sha256(diagnostic_root / label / "fs/statfs.symtypes"),
                    "config_sha256": sha256(diagnostic_root / label / "kernel.config")
                } for label in ("stock", "patched")
            },
            "compile_verified": False, "device_verified": False
        }
        save(diagnostic_root / "diagnostic.json", report)
        print("Stock and patched fs/statfs genksyms diagnostics captured; no kernel image produced.")
        return
    if data["platform"] == "sm8150" and diagnostics_only:
        # Use the exporting translation units: a declaration in another .i file
        # may see incomplete types and produce a different genksyms graph.
        core_targets = ("kernel/module", "kernel/locking/mutex", "kernel/sched/core",
                        "drivers/base/platform", "mm/slub", "drivers/misc/motor",
                        "fs/namespace",
                        "drivers/input/touchscreen/oplus_touchscreen/touchpanel_healthinfo",
                        "drivers/gpu/drm/msm/dsi-staging/dsi_display")
        core_dest = ROOT / "out" / name / rom / "abi-types"
        core_dest.mkdir(parents=True, exist_ok=True)
        for core_target in core_targets:
            # DRM's nested objects belong to the parent composite Makefile.
            if core_target.startswith("drivers/gpu/drm/msm/"):
                run(*options, "-j" + str(os.cpu_count() or 2), "KBUILD_SYMTYPES=1",
                    "drivers/gpu/drm/msm/", env=env)
            else:
                run(*options, "KBUILD_SYMTYPES=1", core_target + ".o", env=env)
            obj = output / (core_target + ".o")
            saved = obj.with_name("." + obj.name + ".cmd").read_text().splitlines()[0]
            if not saved.startswith("cmd_") or ":=" not in saved:
                raise ValueError("Unexpected Kbuild command record")
            command = shlex.split(saved.split(":=", 1)[1].replace("$(pound)", "#").replace("$$", "$"))
            if command[0] != "clang" or command.count("-c") != 1 or command.count("-o") != 1:
                raise ValueError("Unexpected diagnostic compiler command")
            command[command.index("-c")] = "-E"
            command[command.index("-o") + 1] = str(output / (core_target + ".i"))
            command.append("-D__GENKSYMS__")
            run(*command, cwd=output, env=env)
            for suffix in (".i", ".symtypes"):
                shutil.copyfile(output / (core_target + suffix),
                                core_dest / (core_target.replace("/", "_") + suffix))
        target = "drivers/platform/msm/gsi/gsi"
        run(*options, "KBUILD_SYMTYPES=1", target + ".o", env=env)
        run(*options, "KCPPFLAGS=-D__GENKSYMS__", target + ".i", env=env)
        dest = ROOT / "out" / name / rom / "gsi-diagnostics"
        dest.mkdir(parents=True, exist_ok=True)
        for suffix in (".o", ".i", ".symtypes"):
            shutil.copyfile(output / (target + suffix), dest / ("gsi" + suffix))
        shutil.copyfile(output / ".config", dest / "kernel.config")
        (dest / "gsi-symbols.txt").write_text(subprocess.check_output(
            ["llvm-nm", str(output / (target + ".o"))], text=True))
        with (output / (target + ".i")).open("rb") as input_file, \
                (dest / "genksyms-crcs.txt").open("wb") as stdout, \
                (dest / "genksyms-warnings.txt").open("wb") as stderr:
            result = subprocess.run([str(output / "scripts/genksyms/genksyms"), "-w"],
                                    stdin=input_file, stdout=stdout, stderr=stderr)
        save(dest / "diagnostic.json", {"genksyms_returncode": result.returncode,
                                       "compile_verified": False})
        print("GSI symbol-version diagnostics only; no kernel image produced.")
        return
    if protocol is not None:
        run(*options, "-j" + str(os.cpu_count() or 2), "KBUILD_SYMTYPES=1", "net/oplus_modules/data_module/", env=env)
    if data["platform"] == "sm8150":
        # Diagnose vendor -Werror failures before the expensive full Image build.
        run(*options, "-j" + str(os.cpu_count() or 2), "drivers/misc/oplus_motor/",
            "drivers/power/oplus/", "drivers/vservices/", env=env)
    if name == "oneplus-8t":
        run(*options, "-j" + str(os.cpu_count() or 2), "net/ipv4/route.o",
            "net/ipv6/route.o", "net/xfrm/xfrm_policy.o", env=env)
    if diagnostics_only:
        if data["platform"] == "sm8250":
            run(*options, "KBUILD_SYMTYPES=1", "drivers/input/touchscreen/touch.o", env=env)
        dest = ROOT / "out" / name / rom / "abi-types"
        dest.mkdir(parents=True, exist_ok=True)
        for item in output.rglob("*.symtypes"):
            target = dest / item.relative_to(output)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
        for item in (output / "net/oplus_modules/data_module").rglob("*.symversions"):
            print(item.read_text())
        shutil.copyfile(modules / "vendor/oplus/kernel/network/data_module/proto-src/netlink_msg.pb-c.h", dest / "netlink_msg.pb-c.h")
        print("ABI type diagnostics only; no kernel image produced.")
        return
    run(*options, "-j" + str(os.cpu_count() or 2), "Image", env=env)
    actual_release = (output / "include/config/kernel.release").read_text().strip()
    if actual_release != release:
        raise ValueError("Compiled kernel release differs from the registered stock release")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write("Kernel release: `" + actual_release + "`\n\n")
    image = output / "arch/arm64/boot/Image"
    if not image.is_file() or image.stat().st_size < 1024:
        raise RuntimeError("Kernel image missing")
    dest = ROOT / "out" / name / rom
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(image, dest / "Image")
    shutil.copyfile(output / ".config", dest / "kernel.config")
    for diagnostic in ("Module.symvers", "System.map"):
        if (output / diagnostic).is_file():
            shutil.copyfile(output / diagnostic, dest / diagnostic)
    compiler = subprocess.check_output(["clang", "--version"], text=True)
    actions = None
    if os.environ.get("GITHUB_ACTIONS") == "true":
        actions = {key: os.environ[variable] for key, variable in (
            ("repository", "GITHUB_REPOSITORY"), ("run_id", "GITHUB_RUN_ID"),
            ("run_attempt", "GITHUB_RUN_ATTEMPT"), ("ref", "GITHUB_REF"),
            ("commit", "GITHUB_SHA"))}
        actions["url"] = "https://github.com/" + actions["repository"] + "/actions/runs/" + actions["run_id"]
    save(dest / "build.json", {"device": name, "os": rom, "firmware": firmware["build_id"], "kernel_release": actual_release, "stock_kernel_release": stock_release, "kernel_release_suffix": SUFFIX, "kernel": data["kernel"],
        "root_solution": "SukiSU Nova" if is_nova else "ReSukiSU", "root_source": root_source, "root_source_selection": root_source_selection,
        "sukisu_nova": data.get("sukisu_nova"), "resukisu": data.get("resukisu"),
        "susfs": {"version": "v2.3.0", "reference": "engstk/op9", "core_commit": "fc8563b31786129a516311656d15e079e2909f0d"} if is_nova else None,
        "susfs_patch_sha256": [sha256(item) for item in susfs_patch_files], "susfs_disabled_features": ["priority_uid_filter (not implemented by the pinned v2.3.0 Linux 5.4 core)", "SELinux type/AVD registration (requires the newer SUSFS registration API; not present in v2.3.0)"] if is_nova else [],
        "compat_patch_sha256": sha256(compat_patch) if compat_patch.exists() else None, "stock_abi_header_sha256": sha256(stock_abi_header) if stock_abi_header else None, "vendor_patch_sha256": sha256(vendor_patch) if vendor_patch.exists() else None, "vendor": data["vendor"], "patch_sha256": sha256(patch), "image_sha256": sha256(image), "compiler": compiler, "compiler_lock": compiler_lock, "stock_protocol": protocol, "linker": subprocess.check_output([linker, "--version"], text=True).splitlines()[0], "native_features": native_features,
        "module_trust": module_trust, "config_sha256": sha256(output / ".config"),
        "module_symvers_sha256": sha256(dest / "Module.symvers") if (dest / "Module.symvers").is_file() else None,
        "system_map_sha256": sha256(dest / "System.map") if (dest / "System.map").is_file() else None,
        "stock_config_supplied": stock_config, "config_translations": translations,
        "linker_lock": linker_lock, "github_actions": actions, "compile_verified": True, "device_verified": False})
    verify_embedded(firmware, dest)
    from validate_artifacts import validate as validate_artifacts
    validation = validate_artifacts(dest)
    if not validation["passed"]:
        raise RuntimeError("Stage 3.1 artifact validation failed; see validation-report.json")
    print("Compile and stage 3.1 artifact validation complete; stock ABI and on-device checks remain.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", required=True, choices=list(PATCHES))
    parser.add_argument("--os", choices=("coloros", "oxygenos"), default="coloros")
    parser.add_argument("--config", type=pathlib.Path, help="Uncompressed config from the matching stock kernel")
    parser.add_argument("--diagnostics-only", action="store_true")
    parser.add_argument("--abi-type-diagnostics", action="store_true",
                        help="Capture stock and patched fs/statfs genksyms inputs and symtypes")
    args = parser.parse_args()
    if args.diagnostics_only and args.abi_type_diagnostics:
        parser.error("--diagnostics-only and --abi-type-diagnostics are separate modes")
    build(args.device, args.config, args.os, args.diagnostics_only, args.abi_type_diagnostics)
