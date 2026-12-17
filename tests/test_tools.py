import pytest

from laqta.storage import tools


def _fake_ffmpeg_site(folder, checksum=None):
    import hashlib
    import zipfile

    archive = folder / "ffmpeg-release-essentials.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("ffmpeg-9.1-essentials_build/bin/ffmpeg.exe", b"ffmpeg program")
        z.writestr("ffmpeg-9.1-essentials_build/bin/ffprobe.exe", b"ffprobe program")
        z.writestr("ffmpeg-9.1-essentials_build/doc/readme.txt", b"not wanted")
    real = hashlib.sha256(archive.read_bytes()).hexdigest()
    (folder / (archive.name + ".sha256")).write_text(checksum or real)
    return archive.as_uri()


def test_ffmpeg_is_downloaded_checked_and_only_its_two_programs_kept(tmp_path):
    (tmp_path / "site").mkdir()
    url = _fake_ffmpeg_site(tmp_path / "site")
    target, seen = tmp_path / "Laqta" / "ffmpeg", []
    tools.download_ffmpeg(lambda done, total: seen.append((done, total)), url=url, target=target)
    assert (target / "ffmpeg.exe").read_bytes() == b"ffmpeg program"
    assert sorted(p.name for p in target.iterdir()) == ["ffmpeg.exe", "ffprobe.exe"]
    assert seen and seen[-1][0] == seen[-1][1] > 0


def test_a_damaged_ffmpeg_download_is_refused_and_leaves_nothing(tmp_path):
    (tmp_path / "site").mkdir()
    url = _fake_ffmpeg_site(tmp_path / "site", checksum="0" * 64)
    target = tmp_path / "Laqta" / "ffmpeg"
    with pytest.raises(ValueError, match="damaged"):
        tools.download_ffmpeg(url=url, target=target)
    assert list(target.iterdir()) == []


def test_the_downloaded_ffmpeg_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "OWN", tmp_path)
    monkeypatch.setattr(tools.shutil, "which", lambda *a, **k: None)
    tools._found.clear()
    (tmp_path / "ffprobe.exe").write_bytes(b"x")
    assert tools.which("ffprobe") == str(tmp_path / "ffprobe.exe")
    tools._found.clear()
