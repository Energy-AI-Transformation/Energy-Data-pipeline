"""Synthetic transfers only. No credentials, network or NAS required."""
import asyncio
import io
import json
import tarfile
import zipfile

import pytest

from ops.scripts import download_aihub as collector


def test_async_transfers_resume_verified_and_skip_existing(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "ROOT", tmp_path)
    monkeypatch.setattr(collector, "check_nas", lambda stat: None)
    monkeypatch.setattr(collector, "check_space", lambda size: None)
    sns = (485627, 485625, 485624)
    monkeypatch.setattr(collector, "QUEUE", {sn: collector.QUEUE[sn] for sn in sns})
    partial = tmp_path / ".partial"
    partial.mkdir()
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as z:
        z.writestr("test.txt", b"synthetic test data")
    (partial / "485627.ready").write_bytes(payload.getvalue())
    started = []

    async def exercise():
        both_active = asyncio.Event()

        async def receive(session, key, sn, path):
            started.append(sn)
            if len(started) == 2:
                both_active.set()
            await asyncio.wait_for(both_active.wait(), 3)
            raw = io.BytesIO()
            with tarfile.open(fileobj=raw, mode="w") as tar:
                split = collector.QUEUE[sn][0]
                member = tarfile.TarInfo(f"dataset/{split}/{collector.NAMES[sn]}.part0")
                member.size = len(payload.getvalue())
                tar.addfile(member, io.BytesIO(payload.getvalue()))
            stream = asyncio.StreamReader()
            stream.feed_data(raw.getvalue())
            stream.feed_eof()
            await asyncio.to_thread(collector.write_archive, collector.TarReader(stream), sn, path)

        monkeypatch.setattr(collector, "receive", receive)
        await collector.collect("test", {})
        entries = json.loads((tmp_path / "manifest.json").read_text())
        assert set(entries) == set(map(str, sns))
        assert len((tmp_path / "SHA256SUMS.downloaded").read_text().splitlines()) == 3
        assert all((tmp_path / e["path"]).read_bytes() == payload.getvalue() for e in entries.values())
        assert all(not (tmp_path / entries[str(sn)]["path"]).stat().st_mode & 0o177 for sn in started)
        await collector.collect("test", entries)
        assert sorted(started) == [485624, 485625]
        assert not list(partial.iterdir())

    asyncio.run(exercise())


def test_corrupt_ready_is_never_published(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "ROOT", tmp_path)
    monkeypatch.setattr(collector, "check_nas", lambda stat: None)
    ready = tmp_path / "485627.ready"
    ready.write_bytes(b"invalid")
    target = tmp_path / "final.zip"
    with pytest.raises(collector.DownloadError):
        collector.finalize(485627, ready, target)
    assert not target.exists() and not ready.exists()


@pytest.fixture
def thermal(monkeypatch):
    for name in ("DATASET", "ROOT", "QUEUE", "NAMES"):
        monkeypatch.setattr(collector, name, getattr(collector, name))
    collector.configure_514()
    return collector


def test_514_catalog_and_no_local_storage(thermal, tmp_path):
    assert len(thermal.QUEUE) == 42
    assert thermal.NAMES[396859] == "TL10.zip"
    assert sum(n[1] == "S" for n in thermal.NAMES.values()) == 21
    assert thermal.ROOT.is_relative_to(thermal.SHARE)
    with pytest.raises(thermal.StorageError):
        thermal.check_nas(tmp_path.stat())


def test_514_denial_stops_before_next_transfer(thermal, monkeypatch, tmp_path):
    calls = []

    class Refused:
        status = 502
        content_length = 113

        async def read(self):
            return "홈페이지에서 신청 및 승인 후 이용 가능 합니다.".encode()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    def request(self, url, **kwargs):
        calls.append((url, kwargs["params"]["fileSn"]))
        assert not kwargs["allow_redirects"]
        return Refused()

    monkeypatch.setattr(thermal, "ROOT", tmp_path)
    monkeypatch.setattr(thermal, "check_space", lambda size: None)
    monkeypatch.setattr(thermal.aiohttp.ClientSession, "get", request)
    with pytest.raises(thermal.ApprovalRequired):
        asyncio.run(thermal.collect("dummy", {}))
    assert calls == [("https://api.aihub.or.kr/down/0.6/514.do", 62246)]
    assert not list(tmp_path.iterdir())


def test_514_numbered_split_and_wrong_split(thermal, monkeypatch, tmp_path):
    monkeypatch.setattr(thermal, "ROOT", tmp_path)
    monkeypatch.setattr(thermal, "check_nas", lambda stat: None)
    monkeypatch.setattr(thermal, "check_space", lambda size: None)
    for split in ("2.Validation", "1.Training"):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as tar:
            info = tarfile.TarInfo(f"data/{split}/labels/VL1.zip.part0")
            info.size = 3
            tar.addfile(info, io.BytesIO(b"abc"))
        raw.seek(0)
        if split == "2.Validation":
            thermal.write_archive(raw, 62246, tmp_path / "vl")
            assert (tmp_path / "vl").read_bytes() == b"abc"
        else:
            with pytest.raises(thermal.DownloadError):
                thermal.write_archive(raw, 62246, tmp_path / "bad")
