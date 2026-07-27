"""Phase 5: source code inventory + source resolution.

Declaration layer (kernel + U-Boot DTS/Kconfig/defconfig + git provenance) and effective
layer (dtb decompile + built .config) are implemented (M1-M6). Not yet wired: driver
match-table scan, full-tree Kconfig-symbol scan — surfaced in artifact data.notes.
"""

from .scanner import SourceScanner

__all__ = ["SourceScanner"]
