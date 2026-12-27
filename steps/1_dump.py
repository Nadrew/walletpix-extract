import argparse
import ctypes
import json
import struct
import sys
import time
from pathlib import Path

IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x0004D014

SCSI_IOCTL_DATA_OUT = 0
SCSI_IOCTL_DATA_IN = 1
SCSI_IOCTL_DATA_UNSPECIFIED = 2

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

SENSE_LEN = 32
DATA_LEN = 256

DEFAULT_RANGES = [
	(0x001E, 0x001E),
	(0x0100, 0x03FF),
	(0x0480, 0x067F),
	(0x0780, 0x07FF),
	(0x0880, 0x157F),
]

CA_PREAMBLE_CDB = bytes.fromhex("CA11310F30011406071A0C1A")


class SCSI_PASS_THROUGH_DIRECT(ctypes.Structure):
	# 32-bit Windows layout where Cdb sits at +0x1C (verified from x32dbg logs)
	_fields_ = [
		("Length", ctypes.c_ushort),
		("ScsiStatus", ctypes.c_ubyte),
		("PathId", ctypes.c_ubyte),
		("TargetId", ctypes.c_ubyte),
		("Lun", ctypes.c_ubyte),
		("CdbLength", ctypes.c_ubyte),
		("SenseInfoLength", ctypes.c_ubyte),
		("DataIn", ctypes.c_ubyte),
		("_pad0", ctypes.c_ubyte),
		("DataTransferLength", ctypes.c_ulong),
		("TimeOutValue", ctypes.c_ulong),
		("DataBuffer", ctypes.c_void_p),
		("SenseInfoOffset", ctypes.c_ulong),
		("Cdb", ctypes.c_ubyte * 16),
	]


class SPTD_WITH_SENSE(ctypes.Structure):
	_fields_ = [
		("sptd", SCSI_PASS_THROUGH_DIRECT),
		("_align", ctypes.c_ulong),
		("sense", ctypes.c_ubyte * SENSE_LEN),
	]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CreateFileW = kernel32.CreateFileW
CreateFileW.argtypes = [
	ctypes.c_wchar_p,
	ctypes.c_ulong,
	ctypes.c_ulong,
	ctypes.c_void_p,
	ctypes.c_ulong,
	ctypes.c_ulong,
	ctypes.c_void_p,
]
CreateFileW.restype = ctypes.c_void_p

DeviceIoControl = kernel32.DeviceIoControl
DeviceIoControl.argtypes = [
	ctypes.c_void_p,
	ctypes.c_ulong,
	ctypes.c_void_p,
	ctypes.c_ulong,
	ctypes.c_void_p,
	ctypes.c_ulong,
	ctypes.POINTER(ctypes.c_ulong),
	ctypes.c_void_p,
]
DeviceIoControl.restype = ctypes.c_int

CloseHandle = kernel32.CloseHandle
CloseHandle.argtypes = [ctypes.c_void_p]
CloseHandle.restype = ctypes.c_int


def open_device(device_path: str):
	handle = CreateFileW(
		device_path,
		GENERIC_READ | GENERIC_WRITE,
		FILE_SHARE_READ | FILE_SHARE_WRITE,
		None,
		OPEN_EXISTING,
		0,
		None,
	)
	if handle == INVALID_HANDLE_VALUE:
		err = ctypes.get_last_error()
		raise OSError(err, f"CreateFileW failed on {device_path} (winerr={err})")
	return handle


def send_sptd(handle, cdb_bytes: bytes, data_in: int, transfer_len: int = 0, timeout_sec: int = 10):
	pkt = SPTD_WITH_SENSE()
	sptd = pkt.sptd
	sptd.Length = ctypes.sizeof(SCSI_PASS_THROUGH_DIRECT)
	sptd.CdbLength = len(cdb_bytes)
	sptd.SenseInfoLength = SENSE_LEN
	sptd.DataIn = data_in
	sptd.DataTransferLength = transfer_len
	sptd.TimeOutValue = timeout_sec
	sptd.SenseInfoOffset = SPTD_WITH_SENSE.sense.offset

	buf = (ctypes.c_ubyte * max(transfer_len, 1))()
	if transfer_len > 0:
		sptd.DataBuffer = ctypes.addressof(buf)
	else:
		sptd.DataBuffer = None

	for i, b in enumerate(cdb_bytes[:16]):
		sptd.Cdb[i] = b

	returned = ctypes.c_ulong(0)
	ok = DeviceIoControl(
		handle,
		IOCTL_SCSI_PASS_THROUGH_DIRECT,
		ctypes.byref(pkt),
		ctypes.sizeof(pkt),
		ctypes.byref(pkt),
		ctypes.sizeof(pkt),
		ctypes.byref(returned),
		None,
	)
	err = ctypes.get_last_error()
	sense_hex = bytes(pkt.sense).hex()
	data_bytes = bytes(buf[:transfer_len]) if transfer_len > 0 else b""
	return bool(ok), err, sptd.ScsiStatus, sense_hex, data_bytes


def send_ca_preamble(handle, timeout_sec: int = 10):
	return send_sptd(
		handle,
		CA_PREAMBLE_CDB,
		SCSI_IOCTL_DATA_OUT,
		transfer_len=0,
		timeout_sec=timeout_sec,
	)


def read_cd_block(handle, block_index: int, length: int = DATA_LEN, timeout_sec: int = 10):
	cdb = (
		struct.pack(
			">BBBBBBBB",
			0xCD,
			0x11,
			0x31,
			0x0F,
			0x30,
			0x01,
			(length >> 8) & 0xFF,
			length & 0xFF,
		)
		+ struct.pack(">H", block_index)
		+ b"\x00\x00"
	)
	return send_sptd(handle, cdb, SCSI_IOCTL_DATA_IN, transfer_len=length, timeout_sec=timeout_sec)


def parse_range_arg(spec: str):
	parts = spec.split(":", 1)
	start = int(parts[0], 0)
	end = int(parts[1], 0) if len(parts) == 2 else start
	if start > end:
		raise ValueError(f"Invalid range {spec}: start > end")
	return start, end


def scan_signatures(blob: bytes):
	hits = []
	markers = {
		"JPEG_SOI": b"\xFF\xD8\xFF",
		"BMP": b"BM",
		"PNG": b"\x89PNG",
		"GIF": b"GIF8",
	}
	for name, magic in markers.items():
		idx = blob.find(magic)
		if idx != -1:
			hits.append({"type": name, "offset": idx})
	return hits


def dump_range(
	device_path: str,
	start_blk: int,
	end_blk: int,
	out_dir: Path,
	send_ca: bool = True,
	ca_per_range: bool = False,
	retries: int = 3,
	delay_ms: float = 0.0,
	timeout_sec: int = 10,
):
	out_dir.mkdir(parents=True, exist_ok=True)
	bin_name = f"range_{start_blk:04X}_{end_blk:04X}.bin"
	bin_path = out_dir / bin_name

	handle = open_device(device_path)
	range_log = {
		"start_block": f"0x{start_blk:04X}",
		"end_block": f"0x{end_blk:04X}",
		"block_count": end_blk - start_blk + 1,
		"file": bin_name,
		"errors": [],
		"ff_blocks": 0,
		"zero_blocks": 0,
		"data_blocks": 0,
	}

	try:
		if send_ca:
			ok, err, status, sense, _ = send_ca_preamble(handle, timeout_sec=timeout_sec)
			range_log["ca_preamble"] = {"ok": ok, "winerr": err, "status": status, "sense": sense}
			if not ok or status != 0:
				print(f"[WARN] CA preamble failed before 0x{start_blk:04X}: ok={ok} winerr={err} status=0x{status:02X}")

		buf_chunks = []
		total = end_blk - start_blk + 1

		for idx, blk in enumerate(range(start_blk, end_blk + 1), 1):
			attempt = 0
			data = b"\xFF" * DATA_LEN
			succeeded = False

			while attempt <= retries:
				ok, err, status, sense, candidate = read_cd_block(
					handle, blk, DATA_LEN, timeout_sec=timeout_sec
				)
				if ok and status == 0 and len(candidate) == DATA_LEN:
					data = candidate
					succeeded = True
					break

				attempt += 1
				range_log["errors"].append(
					{
						"block": f"0x{blk:04X}",
						"attempt": attempt,
						"ok": ok,
						"winerr": err,
						"status": status,
						"sense": sense,
					}
				)
				backoff = min(0.25 * (2 ** (attempt - 1)), 2.0)
				time.sleep(backoff)

				if ca_per_range or err in (5, 31, 1117, 1167):
					# Reopen handle and re-send CA if the bridge reset
					CloseHandle(handle)
					handle = open_device(device_path)
					if send_ca:
						send_ca_preamble(handle, timeout_sec=timeout_sec)

			if not succeeded:
				print(f"[ERR] Giving up on block 0x{blk:04X}; filling 0xFF placeholder")

			if data == b"\xFF" * DATA_LEN:
				range_log["ff_blocks"] += 1
			elif data == b"\x00" * DATA_LEN:
				range_log["zero_blocks"] += 1
			else:
				range_log["data_blocks"] += 1

			buf_chunks.append(data)

			if delay_ms > 0:
				time.sleep(delay_ms / 1000.0)

			if idx == 1 or idx == total or idx % 256 == 0:
				print(
					f"	0x{start_blk:04X}..0x{end_blk:04X}: {idx}/{total} "
					f"(data={range_log['data_blocks']}, ff={range_log['ff_blocks']}, errs={len(range_log['errors'])})"
				)

		combined = b"".join(buf_chunks)
		bin_path.write_bytes(combined)
		range_log["bytes_written"] = len(combined)
		range_log["signatures"] = scan_signatures(combined)
		return range_log
	finally:
		CloseHandle(handle)


def main():
	parser = argparse.ArgumentParser(description="Extract Walletpix raw blocks via SCSI_PASS_THROUGH_DIRECT.")
	parser.add_argument("device", nargs="?", default=r"\\.\F:", help="Target device path (default: \\\\.\\F:)")
	parser.add_argument("--out", default="walletpix_dump", help="Output directory")
	parser.add_argument("--no-ca", action="store_true", help="Skip 0xCA preamble")
	parser.add_argument("--ca-per-range", action="store_true", help="Re-send 0xCA after bus resets")
	parser.add_argument("--retries", type=int, default=3, help="Retries per block on error")
	parser.add_argument("--delay-ms", type=float, default=0.0, help="Optional pause between blocks")
	parser.add_argument("--timeout", type=int, default=10, help="SPTD timeout in seconds")
	parser.add_argument(
		"--ranges",
		nargs="+",
		help="Optional override ranges like 0x001E 0x0100:0x03FF",
	)
	args = parser.parse_args()

	ranges = [parse_range_arg(r) for r in args.ranges] if args.ranges else DEFAULT_RANGES
	out_dir = Path(args.out)

	manifest = {
		"device": args.device,
		"send_ca": not args.no_ca,
		"block_size": DATA_LEN,
		"ranges": [],
	}

	for start_blk, end_blk in ranges:
		print(f"[DUMP] 0x{start_blk:04X}..0x{end_blk:04X}")
		info = dump_range(
			device_path=args.device,
			start_blk=start_blk,
			end_blk=end_blk,
			out_dir=out_dir,
			send_ca=not args.no_ca,
			ca_per_range=args.ca_per_range,
			retries=args.retries,
			delay_ms=args.delay_ms,
			timeout_sec=args.timeout,
		)
		manifest["ranges"].append(info)
		if info["signatures"]:
			print(f"  [SIG] {info['file']}: {info['signatures']}")

	manifest_path = out_dir / "manifest.json"
	manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
	print(f"\nDone. Wrote {len(ranges)} range files and {manifest_path}")


if __name__ == "__main__":
	main()