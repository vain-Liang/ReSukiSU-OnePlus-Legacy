"""Apply narrowly scoped compatibility fixes to the pinned SukiSU Nova source."""

from pathlib import Path


def apply(kernel_root):
    path = Path(kernel_root) / "kernel_includes.h"
    text = path.read_text(encoding="utf-8")
    old = "#include <linux/static_call.h>\n"
    new = (
        "#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 12, 0)\n"
        "#include <linux/static_call.h>\n"
        "#endif\n"
    )
    if text.count(old) == 1:
        text = text.replace(old, new, 1)
        path.write_text(text, encoding="utf-8")
    elif text.count(new) != 1:
        raise RuntimeError(
            "Pinned SukiSU Nova kernel_includes.h has an unexpected static_call include"
        )
