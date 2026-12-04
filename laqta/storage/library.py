"""The clip library's data side: what is on disk, and the things you can do to it.
No Qt here. Every video action is an ffmpeg stream copy: fast, and no quality loss."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import clips, tools

log = logging.getLogger(__name__)

VIDEO = (".mkv", ".mp4")
EXPORTS = "Exports"
RECENT = datetime.timedelta(minutes=15)  # cleanup never touches something that may still be being written


@dataclass(frozen=True)
class Clip:
    path: Path
    game: str
    when: datetime.datetime
    size: int
    kind: str  # "clip" (saved around events) | "recording" (session or match)
    events: tuple = ()  # dicts {"type", "offset", ...} from the sidecar
    seconds: float | None = None  # known for clips; recordings are probed on demand
    tags: tuple = ()
    favorite: bool = False  # favourites are never removed by automatic cleanup

    @property
    def event_types(self) -> set[str]:
        return {e["type"] for e in self.events}


def scan(root: Path | None = None) -> list[Clip]:
    """Everything Laqta has saved, newest first. Layout: <root>/<Game>/<date>/<video>."""
    found = []
    for path in (root or clips.ROOT).glob("*/*/*"):
        if path.suffix.lower() not in VIDEO or {".trim", ".part"} & set(path.suffixes) or path.parents[1].name == EXPORTS:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        meta: dict = {}
        try:
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        kind = meta.get("kind")
        if kind not in ("clip", "recording"):  # files from before the sidecar said so
            kind = "clip" if meta.get("seconds") is not None or path.name.startswith("Replay") else "recording"
        found.append(
            Clip(
                path=path,
                game=meta.get("game") or path.parents[1].name,
                when=datetime.datetime.fromtimestamp(stat.st_mtime),
                size=stat.st_size,
                kind=kind,
                events=tuple(meta.get("events") or ()),
                seconds=meta.get("seconds"),
                tags=tuple(str(tag) for tag in meta.get("tags") or ()),
                favorite=bool(meta.get("favorite")),
            )
        )
    return sorted(found, key=lambda c: c.when, reverse=True)


def matches(
    clip: Clip,
    game: str | None = None,
    event: str | None = None,
    days: int | None = None,
    kind: str | None = None,
    now: datetime.datetime | None = None,
    text: str = "",
    favorite: bool = False,
) -> bool:
    """Library filter. None, "" and False mean "any"."""
    if favorite and not clip.favorite:
        return False
    if text:
        haystack = " ".join([clip.game, clip.path.name, *clip.tags, *clip.event_types]).casefold()
        if not all(word in haystack for word in text.casefold().split()):
            return False
    if game and clip.game != game:
        return False
    if event and event not in clip.event_types:
        return False
    if kind and clip.kind != kind:
        return False
    if days is not None and clip.when < (now or datetime.datetime.now()) - datetime.timedelta(days=days):
        return False
    return True


def set_meta(path: Path, **fields) -> None:
    """Update a video's sidecar (favorite=..., tags=[...]). Creates it for old recordings that have none."""
    sidecar = path.with_suffix(".json")
    try:
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {"game": path.parents[1].name, "events": []}
    if "tags" in fields:
        seen: dict[str, None] = {}
        for tag in fields["tags"]:
            if tag.strip():
                seen.setdefault(tag.strip()[:40])
        fields["tags"] = list(seen)[:20]
    meta.update(fields)
    tmp = sidecar.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp.replace(sidecar)  # never leave half a file where the event marks were


def add_mark(path: Path, offset: float, kind: str = "manual") -> list[dict]:
    """Add one event mark to a video's sidecar (for example a moment marked while watching).
    Returns the video's events, in time order."""
    sidecar = path.with_suffix(".json")
    try:
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {"game": path.parents[1].name, "events": []}
    events = [e for e in meta.get("events", []) if not (e.get("type") == kind and abs(e.get("offset", -99) - offset) < 1.0)]
    events.append({"type": kind, "source": "manual", "confidence": 1.0, "offset": round(max(0.0, offset), 2)})
    meta["events"] = sorted(events, key=lambda e: e.get("offset", 0))
    tmp = sidecar.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp.replace(sidecar)
    return meta["events"]


def usage(clips: list[Clip]) -> list[tuple[str, int, int]]:
    """Space taken per game, biggest first: (game, bytes, number of videos)."""
    per: dict[str, list[int]] = {}
    for clip in clips:
        entry = per.setdefault(clip.game, [0, 0])
        entry[0] += clip.size
        entry[1] += 1
    return sorted(((game, size, count) for game, (size, count) in per.items()), key=lambda row: -row[1])


def match_info(clip: Clip) -> dict:
    """Champion and mode a plugin noted at the start of the match (League), if any."""
    return next((dict(e.get("data") or {}) for e in clip.events if e.get("type") == "match_start" and e.get("data")), {})


def summary(clip: Clip) -> dict | None:
    """Kills / deaths / assists and the result, for a video whose plugin reported events."""
    counted = [e["type"] for e in clip.events]
    if not any(t in counted for t in ("kill", "death", "assist", "goal", "save", "win", "lose")):
        return None
    result = "win" if "win" in counted else "lose" if "lose" in counted else None
    stats = {"kills": counted.count("kill"), "deaths": counted.count("death"), "assists": counted.count("assist"),
             "result": result, "seconds": clip.seconds}
    if "goal" in counted or "save" in counted:  # a ball game: goals and saves, not kills and deaths
        stats |= {"goals": counted.count("goal"), "saves": counted.count("save")}
    return stats


# -- actions ---------------------------------------------------------------------------


def _run(*args: str, tool: str = "ffmpeg", timeout: float = 120) -> subprocess.CompletedProcess:
    exe = tools.which(tool)
    if exe is None:
        raise OSError(f"{tool} was not found. Install ffmpeg to use this.")
    return subprocess.run([exe, *args], capture_output=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def duration(path: Path) -> float | None:
    try:
        out = _run("-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path), tool="ffprobe", timeout=20)
        return float(out.stdout.decode().strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def repair_cut_off(root: Path | None = None, now: datetime.datetime | None = None) -> list[Path]:
    """Recordings that never finished (a power cut, a crash, OBS closed by force) have no event
    file and no length in their header, so the player cannot show their length or seek in them.
    The video and sound are all there: copying the streams into a new file gives it a length and
    an index. The copy replaces the original only if it kept at least 95% of it, and keeps the
    original's date. Files changed in the last RECENT may still be being written and are left."""
    now = now or datetime.datetime.now()
    fixed = []
    for path in (root or clips.ROOT).glob("*/*/*.mkv"):
        if path.with_suffix(".json").exists() or path.parents[1].name == EXPORTS or {".trim", ".part"} & set(path.suffixes):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if now - datetime.datetime.fromtimestamp(stat.st_mtime) < RECENT or (duration(path) or 0) > 0:
            continue
        part = path.with_suffix(".part.mkv")
        try:
            done = _run("-v", "error", "-y", "-i", str(path), "-map", "0", "-c", "copy", str(part), timeout=1800)
            length = duration(part) if done.returncode == 0 and part.exists() else None
            if not length or part.stat().st_size < 0.95 * stat.st_size:
                log.warning("could not repair %s (length %s)", path, length)
                part.unlink(missing_ok=True)
                continue
            os.utime(part, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # it stays where it was in the clips window
            os.replace(part, path)
        except (OSError, subprocess.TimeoutExpired):
            log.exception("repairing %s failed", path)
            part.unlink(missing_ok=True)
            continue
        path.with_suffix(".json").write_text(json.dumps({"kind": "recording", "game": path.parents[1].name, "seconds": round(length, 2),
                                                         "events": [], "repaired": True}, indent=2), encoding="utf-8")
        log.info("repaired cut-off recording %s (%.0f s)", path, length)
        fixed.append(path)
    return fixed


def thumbnail(path: Path, cache: Path) -> Path | None:
    """A small JPEG for `path`, made once and reused until the video changes."""
    try:
        stat = path.stat()
    except OSError:
        return None
    key = hashlib.sha1(f"v2|{path}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:20]
    target = cache / f"{key}.jpg"
    if target.exists():
        return target
    cache.mkdir(parents=True, exist_ok=True)
    try:
        # A recording opens on a loading screen, often black, so look 30 s in first (a short clip
        # has nothing there and falls through to 2 s, then the start). `thumbnail` picks the most
        # typical of the next 30 frames, which skips a black or flashing one.
        for seek in (["-ss", "30"], ["-ss", "2"], []):
            _run("-y", "-v", "error", *seek, "-i", str(path), "-frames:v", "1", "-vf", "thumbnail=30,scale=480:-2", str(target), timeout=30)
            if target.exists() and target.stat().st_size > 0:
                return target
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _check(done: subprocess.CompletedProcess, target: Path, what: str) -> Path:
    if done.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise OSError(done.stderr.decode(errors="replace").strip()[:300] or f"ffmpeg could not {what} this file")
    return target


def trim(path: Path, start: float, end: float) -> Path:
    """Save seconds [start, end] of `path` as a new file next to it. The original is kept."""
    if not 0 <= start < end:
        raise ValueError("The end must be after the start.")
    target = path.with_name(f"{path.stem} trim {int(start)}-{int(end)}{path.suffix}")
    done = _run("-y", "-v", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(path), "-map", "0", "-c", "copy", str(target))
    _check(done, target, "trim")
    try:  # carry over the event marks that fall inside the cut
        meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        meta["seconds"] = round(end - start, 2)
        meta["events"] = [
            {**e, "offset": round(e["offset"] - start, 2)} for e in meta.get("events", []) if start <= e.get("offset", -1) <= end
        ]
        target.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass
    return target


def moment_spans(offsets: list[float], duration: float, before: float, after: float,
                 longest: float | None = None) -> list[tuple[float, float]]:
    """The stretch to keep around each moment, with overlapping stretches joined into one, but
    never longer than `longest` seconds: a party with a laugh every minute once became one clip
    of 37 minutes. Past that a new stretch starts where the last ended, so nothing is copied twice."""
    spans: list[list[float]] = []
    for offset in sorted(o for o in offsets if 0 <= o <= duration):
        start, end = max(0.0, offset - before), min(duration, offset + after)
        if spans and start <= spans[-1][1]:
            last = spans[-1]
            if longest is None or end - last[0] <= longest:
                last[1] = max(last[1], end)
            elif offset <= last[1]:  # already in the clip, which is as long as it may be: grow it to the limit
                last[1] = max(last[1], min(end, last[0] + longest))
            else:  # a new clip, starting where the last one stops
                spans.append([last[1], end])
        else:
            spans.append([start, end])
    return [(s, e) for s, e in spans if e - s >= 1.0]


def best_spans(offsets: list[float], duration: float, before: float, after: float, count: int) -> list[tuple[float, float]]:
    """The `count` stretches (each `before` + `after` around one moment) holding the most
    moments, none overlapping another, in time order. For laughs: a party with a laugh every
    minute would otherwise copy most of the recording into clips. Pure."""
    moments = sorted(o for o in offsets if 0 <= o <= duration)
    candidates = []
    for o in moments:
        start, end = max(0.0, o - before), min(duration, o + after)
        candidates.append((sum(start <= m <= end for m in moments), -o, start, end))
    chosen: list[tuple[float, float]] = []
    for _, _, start, end in sorted(candidates, reverse=True):  # most moments first; among equals, the earliest
        if len(chosen) >= count:
            break
        if all(end <= s or start >= e for s, e in chosen):
            chosen.append((start, end))
    return sorted(span for span in chosen if span[1] - span[0] >= 1.0)


def cut_moments(path: Path, kind: str | tuple[str, ...], before: float, after: float, label: str,
                longest: float | None = None, best: int | None = None) -> list[Path]:
    """After a recording ends: save a separate clip around each event of `kind` (one type or
    several; for example every laugh, with the minutes that led up to it). The recording itself
    is kept whole. A clip already cut for the same spot is left alone."""
    kinds = (kind,) if isinstance(kind, str) else tuple(kind)
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    duration = float(meta.get("seconds") or 0)
    offsets = [e["offset"] for e in meta.get("events", []) if e.get("type") in kinds]
    made = []
    spans = best_spans(offsets, duration, before, after, best) if best else moment_spans(offsets, duration, before, after, longest)
    for start, end in spans:
        if end - start >= 0.9 * duration:
            continue  # the "clip" would be the whole recording again
        named = path.with_name(f"{label} {path.stem} {int(start // 60):02d}m{int(start % 60):02d}s{path.suffix}")
        if named.exists():
            continue
        cut = trim(path, start, end)
        os.replace(cut, named)
        note = json.loads(cut.with_suffix(".json").read_text(encoding="utf-8"))
        note["kind"] = "clip"
        named.with_suffix(".json").write_text(json.dumps(note, indent=2), encoding="utf-8")
        cut.with_suffix(".json").unlink()
        made.append(named)
    return made


def export(path: Path, root: Path | None = None) -> Path:
    """An MP4 copy in <root>/Exports: phones, browsers and chat apps play MP4 but often not MKV."""
    folder = (root or clips.ROOT) / EXPORTS
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{path.parents[1].name} {path.stem}.mp4"
    # Track 1 is the full mix; phones and chat apps play only the first track anyway.
    done = _run("-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-movflags", "+faststart", str(target), timeout=600)
    return _check(done, target, "export")


# -- auto-cleanup -----------------------------------------------------------------------


def to_delete(clips: list[Clip], max_age_days: int, max_gb: float, now: datetime.datetime) -> list[Clip]:
    """Which files auto-cleanup would remove. 0 switches a rule off. Oldest go first."""
    settled = [c for c in clips if now - c.when >= RECENT and not c.favorite]  # favourites are kept forever
    doomed = [c for c in settled if max_age_days and now - c.when > datetime.timedelta(days=max_age_days)]
    if max_gb:
        total = sum(c.size for c in clips if c not in doomed)
        for clip in sorted((c for c in settled if c not in doomed), key=lambda c: c.when):
            if total <= max_gb * 1024**3:
                break
            doomed.append(clip)
            total -= clip.size
    return doomed


def cleanup(max_age_days: int, max_gb: float, root: Path | None = None) -> int:
    """Permanently delete what the user's limits say to. Returns how many videos went."""
    if not max_age_days and not max_gb:
        return 0
    removed = 0
    for clip in to_delete(scan(root), max_age_days, max_gb, datetime.datetime.now()):
        try:
            clip.path.unlink()
            clip.path.with_suffix(".json").unlink(missing_ok=True)
            removed += 1
        except OSError as e:
            log.warning("cleanup could not delete %s: %s", clip.path, e)
    if removed:
        log.info("auto-cleanup removed %d file(s)", removed)
    return removed
