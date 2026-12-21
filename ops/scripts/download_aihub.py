"""AI Hub 71348 and 514. Stream original archives directly to their NAS mounts."""
import argparse
import asyncio
import csv
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from dotenv import dotenv_values

if __package__:
    from .verify_aihub_71348 import EXPECTED, normalize
else:
    from verify_aihub_71348 import EXPECTED, normalize

SHARE = Path("/mnt/nvme/weather-data/nas-weather")
ROOT = Path("/mnt/iscsi/pv-images/aihub_71348")
DATASET = 71348
ENV = Path(__file__).resolve().parents[2] / ".env"
API = "https://api.aihub.or.kr/down/0.6/{}.do"
GIB = 1024**3
RESERVE = 30 * GIB  # 같은 LUN 을 쓰는 다른 서비스 몫
CHUNK = 4 * 1024**2
SYNC = 64 * 1024**2  # NAS 쓰기가 느려 몰아서 내보내면 그동안 서버 연결이 멈춘다
ATTEMPTS = 4
PARALLEL = 2
NAMES = {int(sn): name.replace(" ", "_")
         for sn, name in (line.split(" ", 1) for line in EXPECTED.strip().splitlines())}

# fileSn: (분할, 파일 이름 앞머리, 크기 상한 GiB). 이 순서대로 받는다.
QUEUE = {
    485636: ("Training", "TL_", 1), 485626: ("Training", "TS_", 1),
    485635: ("Training", "TL_", 1), 485637: ("Training", "TL_", 1), 485638: ("Training", "TL_", 1),
    485639: ("Training", "TL_", 1), 485630: ("Training", "TL_", 1), 485631: ("Training", "TL_", 1),
    485632: ("Training", "TL_", 1), 485633: ("Training", "TL_", 1), 485634: ("Training", "TL_", 1),
    485643: ("Validation", "VS_", 1), 485644: ("Validation", "VS_", 1), 485642: ("Validation", "VS_", 2),
    485628: ("Training", "TS_", 3), 485629: ("Training", "TS_", 3), 485640: ("Validation", "VS_", 6),
    485627: ("Training", "TS_", 13), 485625: ("Training", "TS_", 36),
    485624: ("Other", "1m", 3),
}


def configure_514():
    """Separate CIFS share. The shared PostgreSQL LUN cannot hold these images."""
    global ROOT, QUEUE, NAMES, DATASET
    DATASET = 514
    ROOT = SHARE / "pv-images" / "aihub_514"
    QUEUE, NAMES = {}, {}
    with Path(__file__).with_name("aihub_514.tsv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            sn, name = int(row["fileSn"]), row["name"]
            if not re.fullmatch(r"[VT][LS]\d+\.zip", name) or sn in NAMES:
                raise ValueError("Invalid 514 file list")
            split = "Training" if name[0] == "T" else "Validation"
            limit = int(row["size"]) + 1 if row["unit"] == "GB" else 1
            QUEUE[sn] = (split, name[:2], limit)
            NAMES[sn] = name
    expected = {f"{prefix}{i}.zip" for prefix in ("VL", "TL", "VS", "TS")
                for i in range(1, 4 if prefix.startswith("V") else 19)}
    if len(QUEUE) != 42 or set(NAMES.values()) != expected:
        raise ValueError("Incomplete 514 file list")


class ApprovalRequired(Exception):
    """Do not retry an explicit account-level refusal."""


class DownloadError(Exception):
    """이 파일만의 실패. 다시 시도한다."""


class StorageError(Exception):
    """NAS 문제. 즉시 멈춘다."""


def log(message):
    print(message, flush=True)


def check_nas(stat):
    if DATASET == 514:
        device = f"{os.major(stat.st_dev)}:{os.minor(stat.st_dev)}"
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            fields = left.split()
            if (fields[4] in (str(SHARE), str(ROOT)) and fields[2] == device and "rw" in fields[5].split(",")
                    and right.startswith("cifs ") and right.split()[1].endswith("/nas-weather-data")):
                return
        raise StorageError("514 needs the writable NAS CIFS mount")

    dev = os.path.realpath(f"/sys/dev/block/{os.major(stat.st_dev)}:{os.minor(stat.st_dev)}")
    if not re.search(r"/session\d+/", dev):
        raise StorageError("target is not on an iSCSI device")


def check_space(need):
    if shutil.disk_usage(ROOT).free < need + RESERVE:
        raise StorageError(f"free space below {need / GIB:.1f} GiB + reserve")


def part_offset(number):
    """`.partN` 의 N 이 1GiB 조각 번호든 바이트 위치든 파일 안 위치로 바꾼다."""
    return number if number >= GIB else number * GIB


def parts(tar):
    """tar 의 (ZIP 이름, 원래 경로, 위치, 크기, 스트림) 을 차례로 준다."""
    for member in tar:
        if member.isdir():
            continue
        match = re.fullmatch(r"(.+\.zip)(?:\.part(\d+))?", member.name)
        if not member.isfile() or not match:
            raise DownloadError("unexpected tar member")
        yield Path(match[1]).name, match[1], part_offset(int(match[2] or 0)), member.size, tar.extractfile(member)


def copy_part(source, out, offset, size, progress=lambda n: None):
    out.seek(offset)
    left = size
    while left:
        block = source.read(min(CHUNK, left))
        if not block:
            raise DownloadError("stream ended early")
        out.write(block)
        left -= len(block)
        progress(len(block))


def check_contiguous(spans):
    end = 0
    for offset, size in sorted(spans):
        if offset != end:
            raise DownloadError("missing or overlapping parts")
        end += size
    if not end:
        raise DownloadError("empty response")


def verify_zip(path):
    """모든 항목의 CRC 를 검사하고 (SHA-256, 항목 수) 를 돌려준다."""
    try:
        with zipfile.ZipFile(path) as archive:
            files = sum(not i.is_dir() for i in archive.infolist())
            if not files or archive.testzip() is not None:
                raise DownloadError("ZIP is empty or failed CRC")
    except (zipfile.BadZipFile, EOFError) as error:
        raise DownloadError("invalid ZIP") from error
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest(), files


class TarReader:
    """tarfile 스레드에서 필요한 만큼만 비동기 응답을 읽는다. 별도 파일이나 무제한 큐가 없다."""

    def __init__(self, stream):
        self.stream = stream
        self.loop = asyncio.get_running_loop()

    def read(self, size):
        future = asyncio.run_coroutine_threadsafe(self.stream.read(size), self.loop)
        return future.result()


async def receive(session, key, file_sn, partial):
    # API 키는 최초 요청에만 보낸다. 리다이렉트는 직접 검증한다.
    async with session.get(API.format(DATASET), params={"fileSn": file_sn}, headers={"apikey": key},
                           timeout=aiohttp.ClientTimeout(total=150, connect=30, sock_read=120),
                           allow_redirects=False) as reply:
        if reply.status >= 400:
            # AI Hub returns HTTP 502 even for a missing approval. Check its short text body.
            if reply.content_length is not None and reply.content_length <= 4096:
                message = (await reply.read()).decode("utf-8", errors="replace")
            else:
                message = (await reply.content.read(4096)).decode("utf-8", errors="replace")
            if "신청 및 승인" in message:
                raise ApprovalRequired(f"AI Hub {DATASET}: dataset approval required")
        location = reply.headers.get("Location", "")
        target = urlsplit(location)
        if (reply.status not in {301, 302, 303, 307, 308} or target.scheme != "https"
                or target.username is not None or not (target.hostname or "").endswith(".aihub.or.kr")):
            raise DownloadError(f"API refused the request: HTTP {reply.status}")
    async with session.get(location, allow_redirects=False) as reply:
        if reply.status != 200 or "tar" not in reply.headers.get("Content-Type", ""):
            raise DownloadError(f"stream refused: HTTP {reply.status}")
        log(f"{file_sn} streaming to NAS")
        await asyncio.to_thread(write_archive, TarReader(reply.content), file_sn, partial)


def save_manifest(manifest):
    sums = "".join(f"{e['sha256']}  {e['path']}\n" for e in manifest.values())
    for name, text in (("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1)),
                       ("SHA256SUMS.downloaded", sums)):
        temp = ROOT / ".partial" / name
        with open(temp, "w", encoding="utf-8") as out:
            check_nas(os.fstat(out.fileno()))
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, ROOT / name)


def write_archive(stream, file_sn, partial):
    split, prefix, limit = QUEUE[file_sn]
    check_nas(os.stat(ROOT))
    check_space(limit * GIB)
    spans = []
    started = last = time.monotonic()
    done = 0

    def progress(count):
        nonlocal done, last
        if done // SYNC != (done + count) // SYNC:
            out.flush()
            os.fdatasync(out.fileno())
        done += count
        if time.monotonic() - last > 60:
            last = time.monotonic()
            log(f"{file_sn} {done / GIB:.2f} GiB, {done / 1e6 / (last - started):.1f} MB/s")

    with open(partial, "wb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW, 0o600)) as out:
        check_nas(os.fstat(out.fileno()))
        with tarfile.open(fileobj=stream, mode="r|", bufsize=1024**2) as tar:
            for name, source_path, offset, size, source in parts(tar):
                folders = {split}
                if DATASET == 514:
                    folders.add("1.Training" if split == "Training" else "2.Validation")
                if (folders.isdisjoint(Path(source_path).parts[:-1]) or not name.startswith(prefix)
                        or normalize(name) != normalize(NAMES[file_sn])):
                    raise DownloadError("file does not match requested archive")
                if offset + size > limit * GIB:
                    raise DownloadError("archive is larger than listed")
                check_space(size)
                copy_part(source, out, offset, size, progress)
                out.flush()
                os.fsync(out.fileno())
                spans.append((offset, size))
        check_contiguous(spans)
        os.posix_fadvise(out.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def finalize(file_sn, ready, target):
    check_nas(os.stat(ROOT))
    source = target if target.exists() else ready
    check_nas(source.stat())
    try:
        digest, files = verify_zip(source)
    except DownloadError:
        if source == target:
            raise StorageError(f"{file_sn} existing archive failed verification")
        ready.rename(ready.with_suffix(".zip"))
        raise
    if source == ready:
        target.parent.mkdir(mode=0o700, exist_ok=True)
        check_nas(target.parent.stat())
        os.link(ready, target)
    if ready.exists() and ready.samefile(target):
        ready.unlink()
    directory = os.open(target.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return {"path": str(target.relative_to(ROOT)), "bytes": target.stat().st_size, "files": files,
            "sha256": digest, "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def is_done(entry):
    path = ROOT / entry["path"]
    return path.is_file() and path.stat().st_size == entry["bytes"]


def describe(error):
    """네트워크 예외 문구에는 일회용 주소가 들어갈 수 있어 종류만 남긴다."""
    if isinstance(error, (DownloadError, StorageError)):
        return str(error)
    return type(error).__name__


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=int, choices=(71348, 514), required=True)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.dataset == 514:
        configure_514()
    os.umask(0o077)
    if args.self_test:
        return self_test()
    if ROOT.resolve() != ROOT:
        raise StorageError("unexpected symlink in storage root")
    if DATASET == 514:
        check_nas(SHARE.stat())
        ROOT.mkdir(parents=True, exist_ok=True)
    check_nas(os.stat(ROOT))
    (ROOT / ".partial").mkdir(exist_ok=True)
    lock = open(ROOT / ".partial" / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("another download is running")
    key = dotenv_values(ENV).get("ai_hub")
    if not key:
        sys.exit("ai_hub key is missing from .env")
    manifest_path = ROOT / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}

    try:
        asyncio.run(collect(key, manifest))
    except ApprovalRequired as error:
        log(str(error))
        sys.exit(77)


async def collect(key, manifest):
    transfers = asyncio.Semaphore(PARALLEL)
    verifier = asyncio.Lock()
    pending = []
    for position, sn in enumerate(QUEUE, 1):
        entry = manifest.get(str(sn))
        if entry and is_done(entry):
            continue
        pending.append((position, sn))
    check_space(sum(QUEUE[sn][2] * GIB for _, sn in pending))
    log(f"pending={len(pending)}, async transfers={PARALLEL}, verifier=1")

    async def fetch(position, sn):
        label = f"[{position}/{len(QUEUE)}] {sn}"
        partial = ROOT / ".partial" / f"{sn}.zip"
        ready = partial.with_suffix(".ready")
        target = ROOT / QUEUE[sn][0] / NAMES[sn]
        for attempt in range(1, ATTEMPTS + 1):
            try:
                if not ready.exists() and not target.exists():
                    async with transfers:
                        log(f"{label} start, attempt {attempt}/{ATTEMPTS}")
                        await receive(session, key, sn, partial)
                        await asyncio.to_thread(partial.rename, ready)
                # 검증 중 전송 슬롯을 점유하지 않는다. manifest 갱신도 이 잠금 안에서만 한다.
                async with verifier:
                    log(f"{label} checking CRC and SHA-256")
                    entry = await asyncio.to_thread(finalize, sn, ready, target)
                    manifest[str(sn)] = entry
                    await asyncio.to_thread(save_manifest, manifest)
                    log(f"{label} verified: {entry['path']} ({entry['bytes']} bytes, {entry['files']} files)")
                    return None
            except (DownloadError, aiohttp.ClientError, asyncio.TimeoutError, tarfile.TarError,
                    ConnectionError, TimeoutError) as error:
                log(f"{label} failed: {describe(error)}")
            if attempt < ATTEMPTS:
                await asyncio.sleep(60 * 2 ** (attempt - 1))
        return sn

    timeout = aiohttp.ClientTimeout(total=None, connect=30, sock_read=600)
    async with aiohttp.ClientSession(timeout=timeout, auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar(),
                                     read_bufsize=1024**2) as session:
        # Probe with one small label archive before starting concurrent 514 requests.
        if DATASET == 514 and not manifest and pending:
            if await fetch(*pending.pop(0)) is not None:
                sys.exit("initial 514 transfer failed")
        results = await asyncio.gather(*(fetch(*item) for item in pending))
    failed = [sn for sn in results if sn is not None]
    if failed:
        sys.exit(f"incomplete: {failed}")
    log("all files verified")


def self_test():
    assert part_offset(0) == 0 and part_offset(2) == part_offset(2 * GIB) == 2 * GIB
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        info = tarfile.TarInfo("d/Training/x.zip.part0")
        info.size = 3
        tar.addfile(info, io.BytesIO(b"abc"))
    raw.seek(0)
    with tarfile.open(fileobj=raw, mode="r|") as tar:
        (name, path, offset, size, source), = [(n, p, o, s, io.BytesIO(f.read())) for n, p, o, s, f in parts(tar)]
    out = io.BytesIO()
    copy_part(source, out, offset, size)
    assert (name, path, out.getvalue()) == ("x.zip", "d/Training/x.zip", b"abc")
    check_contiguous([(3, 2), (0, 3)])
    good = io.BytesIO()
    with zipfile.ZipFile(good, "w") as archive:
        archive.writestr("a", b"payload")
    assert zipfile.ZipFile(good).testzip() is None
    for bad in (lambda: check_contiguous([(0, 3), (4, 1)]), lambda: check_contiguous([]),
                lambda: copy_part(io.BytesIO(b"ab"), io.BytesIO(), 0, 3)):
        try:
            bad()
        except DownloadError:
            continue
        raise AssertionError("bad input was accepted")
    try:
        check_nas(os.stat("/"))
    except StorageError:
        pass
    else:
        raise AssertionError("local disk was accepted")
    check_nas(os.stat(SHARE if DATASET == 514 else ROOT))
    assert len(QUEUE) == (42 if DATASET == 514 else 20)
    print("ok")


if __name__ == "__main__":
    main()
