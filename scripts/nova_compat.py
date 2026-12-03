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

    # Linux 5.4 does not provide strncpy_from_user_nofault(). Nova's
    # kernel_compat.h exposes ksu_strncpy_from_user_nofault(), which wraps
    # the appropriate API for this kernel generation. The SUSFS-enabled
    # sulog branch had one direct call that bypassed this compatibility layer.
    event_path = Path(kernel_root) / "sulog" / "event.c"
    event_text = event_path.read_text(encoding="utf-8")
    old_call = "strncpy_from_user_nofault(arg, (const void __user *)untagged_addr((unsigned long)arg_user), sizeof(arg));"
    new_call = "ksu_strncpy_from_user_nofault(arg, (const void __user *)untagged_addr((unsigned long)arg_user), sizeof(arg));"
    if event_text.count(old_call) == 1:
        event_text = event_text.replace(old_call, new_call, 1)
        event_path.write_text(event_text, encoding="utf-8")
    elif event_text.count(new_call) != 1:
        raise RuntimeError(
            "Pinned SukiSU Nova sulog/event.c has an unexpected nofault copy call"
        )
