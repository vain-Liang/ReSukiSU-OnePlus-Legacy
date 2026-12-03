"""Keep the compiled kernel release identical to the registered stock release."""
import re

SUFFIX = ""


def branded_release(stock):
    if not isinstance(stock, str) or not re.fullmatch(r"[A-Za-z0-9._+-]+", stock):
        raise ValueError("Invalid stock kernel release")
    if len(stock.encode()) > 64:
        raise ValueError("Stock kernel release exceeds the UTS limit")
    return stock


def validate_release(manifest, stock, config):
    actual = manifest.get("kernel_release")
    if (actual != stock
            or manifest.get("stock_kernel_release") != stock
            or manifest.get("kernel_release_suffix", "") != ""):
        raise ValueError("Kernel release differs from the registered stock kernel release")
    if "CONFIG_MODVERSIONS=y" not in config.read_text().splitlines():
        raise ValueError("Stock kernel release requires CONFIG_MODVERSIONS")
