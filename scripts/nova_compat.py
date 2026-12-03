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

    # SUSFS v2.3.0 has no SELinux type/AVD registration API. Nova's
    # sepolicy.c was written for the newer SUSFS registration interface,
    # so CONFIG_KSU_SUSFS alone must not enable these references. Keep the
    # integration available for a future core that explicitly advertises
    # CONFIG_KSU_SUSFS_SELINUX_REGISTRATION.
    policy_path = Path(kernel_root) / "selinux" / "sepolicy.c"
    policy_text = policy_path.read_text(encoding="utf-8")
    old_declarations = """#ifdef CONFIG_KSU_SUSFS
extern int susfs_add_sus_avd_allowed_by_type(u32 s_type, u32 t_type, u16 type, u32 orig_avd_allowed);
extern int susfs_add_sus_type(const char *secctx, u32 type_value);
#endif // #ifdef CONFIG_KSU_SUSFS
"""
    new_declarations = """#if defined(CONFIG_KSU_SUSFS) && defined(CONFIG_KSU_SUSFS_SELINUX_REGISTRATION)
extern int susfs_add_sus_avd_allowed_by_type(u32 s_type, u32 t_type, u16 type, u32 orig_avd_allowed);
extern int susfs_add_sus_type(const char *secctx, u32 type_value);
#endif // CONFIG_KSU_SUSFS && CONFIG_KSU_SUSFS_SELINUX_REGISTRATION
"""
    if policy_text.count(old_declarations) == 1:
        policy_text = policy_text.replace(old_declarations, new_declarations, 1)
    elif policy_text.count(new_declarations) != 1:
        raise RuntimeError("Pinned Nova sepolicy.c has unexpected SUSFS declarations")

    old_avd = """#ifdef CONFIG_KSU_SUSFS
        susfs_add_sus_avd_allowed_by_type(src->value, tgt->value, cls->value, node->datum.u.data);
#endif // #ifdef CONFIG_KSU_SUSFS
"""
    new_avd = """#if defined(CONFIG_KSU_SUSFS) && defined(CONFIG_KSU_SUSFS_SELINUX_REGISTRATION)
        susfs_add_sus_avd_allowed_by_type(src->value, tgt->value, cls->value, node->datum.u.data);
#endif // CONFIG_KSU_SUSFS && CONFIG_KSU_SUSFS_SELINUX_REGISTRATION
"""
    if policy_text.count(old_avd) == 1:
        policy_text = policy_text.replace(old_avd, new_avd, 1)
    elif policy_text.count(new_avd) != 1:
        raise RuntimeError("Pinned Nova sepolicy.c has unexpected SUSFS AVD registration call")

    old_type = """#ifdef CONFIG_KSU_SUSFS
    susfs_add_sus_type(type_name, type->value);
#endif // #ifdef CONFIG_KSU_SUSFS
"""
    new_type = """#if defined(CONFIG_KSU_SUSFS) && defined(CONFIG_KSU_SUSFS_SELINUX_REGISTRATION)
    susfs_add_sus_type(type_name, type->value);
#endif // CONFIG_KSU_SUSFS && CONFIG_KSU_SUSFS_SELINUX_REGISTRATION
"""
    if policy_text.count(old_type) == 1:
        policy_text = policy_text.replace(old_type, new_type, 1)
    elif policy_text.count(new_type) != 1:
        raise RuntimeError("Pinned Nova sepolicy.c has unexpected SUSFS type registration call")
    policy_path.write_text(policy_text, encoding="utf-8")
