"""Apply the Nova SUSFS UID-transition hook using exact source anchors."""
from pathlib import Path


def apply(source):
    path = Path(source) / "kernel/sys.c"
    text = path.read_text(encoding="utf-8")
    declaration_anchor = "\tint retval;\n\tkuid_t kruid, keuid, ksuid;\n"
    declaration = (
        "\tint retval;\n\tkuid_t kruid, keuid, ksuid;\n"
        "#ifdef CONFIG_KSU_SUSFS\n"
        "\tuid_t old_uid = current_uid().val;\n"
        "\textern int ksu_handle_umount(uid_t, uid_t);\n"
        "#endif\n"
    )
    call_anchor = (
        "\tretval = security_task_fix_setuid(new, old, LSM_SETID_RES);\n"
        "\tif (retval < 0)\n"
        "\t\tgoto error;\n"
        "\n"
        "\treturn commit_creds(new);\n"
    )
    call = (
        "\tretval = security_task_fix_setuid(new, old, LSM_SETID_RES);\n"
        "\tif (retval < 0)\n"
        "\t\tgoto error;\n"
        "\n"
        "\tretval = commit_creds(new);\n"
        "#ifdef CONFIG_KSU_SUSFS\n"
        "\tif (!retval)\n"
        "\t\tksu_handle_umount(old_uid, current_uid().val);\n"
        "#endif\n"
        "\treturn retval;\n"
    )
    if text.count(declaration_anchor) != 1:
        if declaration not in text:
            raise RuntimeError("Cannot uniquely locate __sys_setresuid declaration anchor")
    else:
        text = text.replace(declaration_anchor, declaration, 1)
    if text.count(call_anchor) != 1:
        if call not in text:
            raise RuntimeError("Cannot uniquely locate __sys_setresuid commit_creds anchor")
    else:
        text = text.replace(call_anchor, call, 1)
    path.write_text(text, encoding="utf-8")
