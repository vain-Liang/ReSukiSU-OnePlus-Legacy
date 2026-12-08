"""Capture the exact preprocessor stream consumed by genksyms for fs/statfs.c."""
import pathlib
import re
import shutil

from project import run, sha256


def capture(label, source, output, options, env, destination):
    """Build fs/statfs.o with KBUILD_SYMTYPES and tee genksyms' real stdin."""
    makefile = pathlib.Path(source) / "scripts/Makefile.build"
    original = makefile.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(\$\(CPP\) -D__GENKSYMS__ \$\(c_flags\) \$< \|)[ \t]*\\\n"
        r"[ \t]*(scripts/genksyms/genksyms)"
    )
    instrumented, count = pattern.subn(
        r"\1 tee $(2:.symtypes=.genksyms.i) | \\\n    \2", original, count=1
    )
    if count != 1:
        raise RuntimeError("Cannot instrument the exact Kbuild genksyms pipeline")
    makefile.write_text(instrumented, encoding="utf-8")
    try:
        run(*options, "KBUILD_SYMTYPES=1", "fs/statfs.o", env=env)
    finally:
        makefile.write_text(original, encoding="utf-8")

    generated = (
        pathlib.Path(output) / "fs/statfs.genksyms.i",
        pathlib.Path(output) / "fs/statfs.symtypes",
    )
    for path in generated:
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError("Missing genksyms diagnostic output: " + str(path))
    destination.mkdir(parents=True, exist_ok=True)
    fs_destination = destination / "fs"
    fs_destination.mkdir()
    for path in generated:
        shutil.copyfile(path, fs_destination / path.name)
    shutil.copyfile(pathlib.Path(output) / ".config", destination / "kernel.config")
    command_file = pathlib.Path(output) / "fs/.statfs.o.cmd"
    if command_file.is_file():
        shutil.copyfile(command_file, destination / "statfs.o.cmd")
    print(label, "genksyms input SHA-256:", sha256(fs_destination / "statfs.genksyms.i"), flush=True)
    print(label, "symtypes SHA-256:", sha256(fs_destination / "statfs.symtypes"), flush=True)
