# WalletPix Photo Recovery CLI

A three-stage recovery pipeline for extracting stored images from legacy **WalletPix** devices using Windows SCSI pass-through (`IOCTL_SCSI_PASS_THROUGH_DIRECT`), grouping active 256-byte blocks into slot dumps, and decoding `128x96` big-endian `RGB565` frames to PNG.

## Requirements

* **OS:** Windows (Administrator privileges required for live SCSI extraction)
* **Python:** **32-bit Python** for Stage 1 (`1_dump.py` uses a 32-bit `SCSI_PASS_THROUGH_DIRECT` / `SPTD_WITH_SENSE` structure layout)
* **Packages (Stage 3):** `numpy`, `pillow`

```bash
pip install numpy pillow
```

## Quick Start

Run from an **elevated (Administrator) 32-bit Python** prompt:

```bash
python extract.py \\.\F:
```

Drive-letter shorthand is also accepted (`F:`, `F:\`, or `F`) and normalized to `\\.\F:` before invoking `1_dump.py`.

Output lands under `walletpix_dump/` by default:

* `range_*.bin` & `manifest.json` — Raw extracted block ranges and error/signature logs
* `slots/slot_*.bin` — Contiguous non-blank 256-byte block spans (`range_001E_001E.bin` skipped)
* `png_final/slot_*.png` — Decoded `128x96` RGB PNG images

## Common Usage

```bash
# Custom output directory
python extract.py F: --dump-dir D:\recovery\walletpix_dump

# Override volume label check or bypass it
python extract.py F: --expected-label WalletPix
python extract.py F: --force-label

# Re-run slot splitting and PNG decoding from an existing dump (no Admin / 32-bit needed)
python extract.py --skip-extract --clean-slots

# Re-decode PNGs only
python extract.py --skip-extract --skip-slots

# SCSI transport tuning
python extract.py F: --retries 5 --timeout 20 --ca-per-range
```

## Pipeline Details

1. **Stage 1 (`steps/1_dump.py`):** Opens the target handle, optionally sends the `0xCA` unlock preamble, reads 256-byte blocks via `0xCD` across the default ranges (`0x001E`, `0x0100..0x03FF`, `0x0480..0x067F`, `0x0780..0x07FF`, `0x0880..0x157F`), retries transient bus errors (filling `0xFF` on exhausted retries), and writes `manifest.json`.
2. **Stage 2 (`steps/2_dump2slot.py`):** Scans `range_*.bin` (excluding `range_001E_001E.bin`), drops all-`0x00` and all-`0xFF` 256-byte blocks, and writes contiguous runs as `slot_XX_<range>_b<start>-<end>_n<count>.bin`.
3. **Stage 3 (`steps/3_slot2png.py`):** Reads `slot_*.bin`, skips files shorter than `24,576` bytes (`128 * 96 * 2`) or flat-edged frames, converts big-endian `RGB565` (`>u2`) to 8-bit RGB, and writes `slot_XX.png`.

## Troubleshooting

* **Access denied / `CreateFileW` failure:** Confirm the shell is running as Administrator and verify the drive letter in Disk Management (`diskmgmt.msc`).
* **Label mismatch (`exit code 2`):** Double-check that the drive letter belongs to the WalletPix unit before passing `--force-label`.
* **Missing or garbled frames:** Inspect `manifest.json` for `errors` or high `ff_blocks` counts; try `--ca-per-range` or higher `--retries`. Keep a backup copy of `range_*.bin` and `slots/` before any manual cleanup.