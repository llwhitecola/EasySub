"""
Pure-Python Matroska (MKV) EBML reader for S_TEXT/WEBVTT subtitle tracks.

MKVToolNix (mkvmerge) stores WebVTT in MKV using CodecID `S_TEXT/WEBVTT`, which
FFmpeg's matroskadec does not map to AV_CODEC_ID_WEBVTT (causing ffprobe to
report an unknown codec and ffmpeg to refuse extraction). This module parses
the MKV Tracks header and streams Clusters while seeking past video/audio
payloads so full-length movies extract in ~1 second with zero extra binaries.
"""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path
from typing import Any, BinaryIO

# Matroska EBML Element IDs
_ID_EBML = 0x1A45DFA3
_ID_SEGMENT = 0x18538067
_ID_INFO = 0x1549A966
_ID_TIMESTAMP_SCALE = 0x2AD7B1
_ID_TRACKS = 0x1654AE6B
_ID_TRACK_ENTRY = 0xAE
_ID_TRACK_NUMBER = 0xD7
_ID_TRACK_TYPE = 0x83
_ID_FLAG_DEFAULT = 0x88
_ID_FLAG_FORCED = 0x55AA
_ID_NAME = 0x536E
_ID_LANGUAGE = 0x22B59C
_ID_LANGUAGE_BCP47 = 0x22B59D
_ID_CODEC_ID = 0x86
_ID_CODEC_PRIVATE = 0x63A2
_ID_CONTENT_ENCODINGS = 0x6D80
_ID_CONTENT_ENCODING = 0x6240
_ID_CONTENT_COMPRESSION = 0x5034
_ID_CONTENT_COMP_ALGO = 0x4254
_ID_CONTENT_COMP_SETTINGS = 0x4255
_ID_CLUSTER = 0x1F43B675
_ID_CLUSTER_TIMESTAMP = 0xE7
_ID_BLOCK_GROUP = 0xA0
_ID_BLOCK = 0xA1
_ID_BLOCK_DURATION = 0x9B
_ID_BLOCK_ADDITIONS = 0x75A1
_ID_BLOCK_MORE = 0xA6
_ID_BLOCK_ADDITIONAL = 0xA5
_ID_SIMPLE_BLOCK = 0xA3

_TOP_LEVEL_SEGMENT_IDS = {
    _ID_CLUSTER, _ID_INFO, _ID_TRACKS,
    0x114D9B74,  # SeekHead
    0x1C53BB6B,  # Cues
    0x1254C367,  # Tags
    0x1941A469,  # Attachments
    0x1043A770,  # Chapters
}

_WEBVTT_CODEC_IDS = {
    "S_TEXT/WEBVTT",
    "D_WEBVTT/SUBTITLES",
    "D_WEBVTT/CAPTIONS",
    "D_WEBVTT/DESCRIPTIONS",
    "D_WEBVTT/METADATA",
}


def _read_vint(f: BinaryIO, *, mask_marker: bool) -> tuple[int, int] | None:
    """Read an EBML variable-length integer. Returns (value, byte_length) or None at EOF."""
    b0 = f.read(1)
    if not b0:
        return None
    first = b0[0]
    if first == 0:
        return None
    mask = 0x80
    length = 1
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8:
        return None
    rest = f.read(length - 1)
    if len(rest) != length - 1:
        return None
    val = (first & (mask - 1)) if mask_marker else first
    for b in rest:
        val = (val << 8) | b
    return val, length


def _read_vint_from_bytes(buf: bytes, pos: int, *, mask_marker: bool) -> tuple[int, int] | None:
    if pos >= len(buf):
        return None
    first = buf[pos]
    if first == 0:
        return None
    mask = 0x80
    length = 1
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or pos + length > len(buf):
        return None
    val = (first & (mask - 1)) if mask_marker else first
    for i in range(1, length):
        val = (val << 8) | buf[pos + i]
    return val, length


def _is_unknown_size(val: int, length: int) -> bool:
    return val == (1 << (7 * length)) - 1


def _read_elem_header(f: BinaryIO, limit: int) -> tuple[int, int, int] | None:
    """Read (elem_id, data_size, data_end_offset). data_size == -1 means unknown size."""
    if f.tell() >= limit:
        return None
    eid_pair = _read_vint(f, mask_marker=False)
    if eid_pair is None:
        return None
    eid, _ = eid_pair
    if f.tell() >= limit:
        return None
    sz_pair = _read_vint(f, mask_marker=True)
    if sz_pair is None:
        return None
    sz, sz_len = sz_pair
    if _is_unknown_size(sz, sz_len):
        return eid, -1, limit
    end = min(limit, f.tell() + sz)
    return eid, sz, end


def _read_uint(buf: bytes) -> int:
    val = 0
    for b in buf:
        val = (val << 8) | b
    return val


def _parse_content_encodings(buf: bytes) -> tuple[int | None, bytes]:
    """Return (comp_algo, comp_settings) from ContentEncodings payload."""
    comp_algo: int | None = None
    comp_settings = b""
    pos = 0
    n = len(buf)
    while pos < n:
        eid_p = _read_vint_from_bytes(buf, pos, mask_marker=False)
        if not eid_p:
            break
        eid, elen = eid_p
        pos += elen
        sz_p = _read_vint_from_bytes(buf, pos, mask_marker=True)
        if not sz_p:
            break
        sz, slen = sz_p
        pos += slen
        end = min(n, pos + sz)
        payload = buf[pos:end]
        pos = end
        if eid in (_ID_CONTENT_ENCODING, _ID_CONTENT_COMPRESSION):
            sub_algo, sub_settings = _parse_content_encodings(payload)
            if sub_algo is not None:
                comp_algo = sub_algo
            if sub_settings:
                comp_settings = sub_settings
        elif eid == _ID_CONTENT_COMP_ALGO:
            comp_algo = _read_uint(payload)
        elif eid == _ID_CONTENT_COMP_SETTINGS:
            comp_settings = payload
    return comp_algo, comp_settings


def _parse_track_entry(buf: bytes) -> dict[str, Any]:
    info: dict[str, Any] = {
        "track_number": 0,
        "track_type": 0,
        "codec_id": "",
        "language": "",
        "title": "",
        "default": True,  # Matroska spec default for FlagDefault is 1
        "forced": False,
        "codec_private": b"",
        "comp_algo": None,
        "comp_settings": b"",
    }
    lang_bcp47 = ""
    pos = 0
    n = len(buf)
    while pos < n:
        eid_p = _read_vint_from_bytes(buf, pos, mask_marker=False)
        if not eid_p:
            break
        eid, elen = eid_p
        pos += elen
        sz_p = _read_vint_from_bytes(buf, pos, mask_marker=True)
        if not sz_p:
            break
        sz, slen = sz_p
        pos += slen
        end = min(n, pos + sz)
        payload = buf[pos:end]
        pos = end
        if eid == _ID_TRACK_NUMBER:
            info["track_number"] = _read_uint(payload)
        elif eid == _ID_TRACK_TYPE:
            info["track_type"] = _read_uint(payload)
        elif eid == _ID_CODEC_ID:
            info["codec_id"] = payload.decode("ascii", errors="ignore").strip()
        elif eid == _ID_LANGUAGE:
            info["language"] = payload.decode("ascii", errors="ignore").strip()
        elif eid == _ID_LANGUAGE_BCP47:
            lang_bcp47 = payload.decode("ascii", errors="ignore").strip()
        elif eid == _ID_NAME:
            info["title"] = payload.decode("utf-8", errors="replace").strip()
        elif eid == _ID_FLAG_DEFAULT:
            info["default"] = bool(_read_uint(payload))
        elif eid == _ID_FLAG_FORCED:
            info["forced"] = bool(_read_uint(payload))
        elif eid == _ID_CODEC_PRIVATE:
            info["codec_private"] = payload
        elif eid == _ID_CONTENT_ENCODINGS:
            info["comp_algo"], info["comp_settings"] = _parse_content_encodings(payload)
    if lang_bcp47 and not info["language"]:
        info["language"] = lang_bcp47
    return info


def _scan_mkv_header(f: BinaryIO, file_size: int) -> tuple[int, list[dict[str, Any]], int, int]:
    """
    Scan EBML + Segment up to the first Cluster (or end of Tracks + Info).
    Returns (timestamp_scale_ns, subtitle_tracks, segment_data_start, segment_end).
    """
    f.seek(0)
    hdr = _read_elem_header(f, file_size)
    if not hdr or hdr[0] != _ID_EBML:
        return 1_000_000, [], 0, 0
    f.seek(hdr[2])

    seg_hdr = _read_elem_header(f, file_size)
    while seg_hdr and seg_hdr[0] != _ID_SEGMENT:
        f.seek(seg_hdr[2])
        seg_hdr = _read_elem_header(f, file_size)
    if not seg_hdr:
        return 1_000_000, [], 0, 0

    seg_start = f.tell()
    seg_end = seg_hdr[2]
    ts_scale = 1_000_000
    sub_tracks: list[dict[str, Any]] = []
    seen_info = False
    seen_tracks = False

    while f.tell() < seg_end:
        el = _read_elem_header(f, seg_end)
        if not el:
            break
        eid, sz, end = el
        if eid == _ID_INFO and sz > 0 and sz < 1_048_576:
            seen_info = True
            info_end = end
            while f.tell() < info_end:
                sub = _read_elem_header(f, info_end)
                if not sub:
                    break
                if sub[0] == _ID_TIMESTAMP_SCALE and 0 < sub[1] <= 8:
                    ts_scale = _read_uint(f.read(sub[1])) or 1_000_000
                f.seek(sub[2])
            f.seek(end)
        elif eid == _ID_TRACKS and sz > 0 and sz < 8_388_608:
            seen_tracks = True
            tracks_end = end
            sub_idx = 0
            while f.tell() < tracks_end:
                sub = _read_elem_header(f, tracks_end)
                if not sub:
                    break
                if sub[0] == _ID_TRACK_ENTRY and sub[1] > 0:
                    entry = _parse_track_entry(f.read(sub[1]))
                    if entry["track_type"] == 0x11:  # subtitle track
                        entry["sub_index"] = sub_idx
                        sub_idx += 1
                        sub_tracks.append(entry)
                f.seek(sub[2])
            f.seek(end)
        elif eid == _ID_CLUSTER:
            if seen_tracks and seen_info:
                break
            # Some files place Tracks after Clusters; stop scanning clusters in header probe
            if seen_tracks:
                break
            f.seek(end)
        else:
            f.seek(end)

    return ts_scale, sub_tracks, seg_start, seg_end


def probe_mkv_subtitle_tracks(video_path: str | Path) -> list[dict[str, Any]]:
    """Return all Matroska subtitle tracks (including S_TEXT/WEBVTT) from an MKV file."""
    path = Path(video_path)
    if path.suffix.lower() not in (".mkv", ".mka", ".webm"):
        return []
    try:
        size = path.stat().st_size
        if size < 16:
            return []
        with path.open("rb") as f:
            _, tracks, _, _ = _scan_mkv_header(f, size)
            return tracks
    except OSError:
        return []


def is_mkv_webvtt_codec_id(codec_id: str) -> bool:
    return (codec_id or "").strip().upper() in _WEBVTT_CODEC_IDS


def _format_vtt_ts(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{millis:03d}"


def _decode_payload(raw: bytes, comp_algo: int | None, comp_settings: bytes) -> bytes:
    if comp_algo == 0:  # zlib
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return raw
    if comp_algo == 3 and comp_settings:  # header stripping
        return comp_settings + raw
    return raw


def _parse_block_additional(buf: bytes) -> bytes:
    """Extract first BlockAdditional payload from BlockAdditions."""
    pos = 0
    n = len(buf)
    while pos < n:
        eid_p = _read_vint_from_bytes(buf, pos, mask_marker=False)
        if not eid_p:
            break
        eid, elen = eid_p
        pos += elen
        sz_p = _read_vint_from_bytes(buf, pos, mask_marker=True)
        if not sz_p:
            break
        sz, slen = sz_p
        pos += slen
        end = min(n, pos + sz)
        payload = buf[pos:end]
        pos = end
        if eid == _ID_BLOCK_MORE:
            found = _parse_block_additional(payload)
            if found:
                return found
        elif eid == _ID_BLOCK_ADDITIONAL:
            return payload
    return b""


def extract_mkv_webvtt_tracks(
    video_path: str | Path,
    track_outputs: dict[int, Path],
) -> dict[int, bool]:
    """
    Extract specified Matroska subtitle tracks (keyed by TrackNumber) to WebVTT files.
    Seeks past all video/audio blocks for high speed on large MKV files.
    """
    path = Path(video_path)
    results = {tn: False for tn in track_outputs}
    if not track_outputs:
        return results

    try:
        file_size = path.stat().st_size
    except OSError:
        return results

    with path.open("rb") as f:
        ts_scale, all_tracks, seg_start, seg_end = _scan_mkv_header(f, file_size)
        if seg_end <= seg_start:
            return results

        meta_by_tn = {t["track_number"]: t for t in all_tracks if t["track_number"] in track_outputs}
        if not meta_by_tn:
            return results

        cues_by_tn: dict[int, list[tuple[int, int, str, str, str]]] = {tn: [] for tn in meta_by_tn}
        target_tns = set(meta_by_tn.keys())

        # Scan all Clusters in the Segment
        f.seek(seg_start)
        while f.tell() < seg_end:
            el = _read_elem_header(f, seg_end)
            if not el:
                break
            eid, sz, end = el
            if eid != _ID_CLUSTER:
                f.seek(end)
                continue

            cluster_ts = 0
            while f.tell() < end:
                sub_pos = f.tell()
                sub = _read_elem_header(f, end)
                if not sub:
                    break
                seid, ssz, send = sub
                if sz == -1 and seid in _TOP_LEVEL_SEGMENT_IDS:
                    f.seek(sub_pos)
                    break
                if seid == _ID_CLUSTER_TIMESTAMP and 0 < ssz <= 8:
                    cluster_ts = _read_uint(f.read(ssz))
                    f.seek(send)
                elif seid == _ID_SIMPLE_BLOCK and ssz > 4:
                    # Peek TrackNumber VINT first; seek past video/audio immediately!
                    tn_p = _read_vint(f, mask_marker=True)
                    if tn_p and tn_p[0] in target_tns:
                        tn = tn_p[0]
                        rel_ts_bytes = f.read(2)
                        flags_bytes = f.read(1)
                        if len(rel_ts_bytes) == 2 and len(flags_bytes) == 1:
                            rel_ts = struct.unpack(">h", rel_ts_bytes)[0]
                            rem = send - f.tell()
                            if rem > 0:
                                raw = f.read(rem)
                                meta = meta_by_tn[tn]
                                payload = _decode_payload(raw, meta["comp_algo"], meta["comp_settings"])
                                text = payload.decode("utf-8", errors="replace").strip("\r\n\x00")
                                if text:
                                    start_ms = int(round(((cluster_ts + rel_ts) * ts_scale) / 1_000_000.0))
                                    cues_by_tn[tn].append((start_ms, start_ms + 2000, "", "", text))
                    f.seek(send)
                elif seid == _ID_BLOCK_GROUP and ssz > 0:
                    bg_tn = 0
                    bg_rel_ts = 0
                    bg_dur_ticks: int | None = None
                    bg_payload = b""
                    bg_extra = b""
                    while f.tell() < send:
                        be = _read_elem_header(f, send)
                        if not be:
                            break
                        beid, bsz, bend = be
                        if beid == _ID_BLOCK and bsz > 4:
                            tn_p = _read_vint(f, mask_marker=True)
                            if tn_p and tn_p[0] in target_tns:
                                bg_tn = tn_p[0]
                                rel_bytes = f.read(2)
                                flags_bytes = f.read(1)
                                if len(rel_bytes) == 2 and len(flags_bytes) == 1:
                                    bg_rel_ts = struct.unpack(">h", rel_bytes)[0]
                                    rem = bend - f.tell()
                                    if rem > 0:
                                        bg_payload = f.read(rem)
                            else:
                                # Non-subtitle BlockGroup: skip the rest of the BlockGroup immediately
                                f.seek(send)
                                bg_tn = 0
                                break
                        elif beid == _ID_BLOCK_DURATION and 0 < bsz <= 8 and bg_tn:
                            bg_dur_ticks = _read_uint(f.read(bsz))
                        elif beid == _ID_BLOCK_ADDITIONS and bsz > 0 and bg_tn:
                            bg_extra = _parse_block_additional(f.read(bsz))
                        f.seek(bend)

                    if bg_tn and bg_payload:
                        meta = meta_by_tn[bg_tn]
                        decoded = _decode_payload(bg_payload, meta["comp_algo"], meta["comp_settings"])
                        text = decoded.decode("utf-8", errors="replace").strip("\r\n\x00")
                        if text:
                            start_ms = int(round(((cluster_ts + bg_rel_ts) * ts_scale) / 1_000_000.0))
                            dur_ms = (
                                int(round((bg_dur_ticks * ts_scale) / 1_000_000.0))
                                if bg_dur_ticks is not None
                                else 2000
                            )
                            end_ms = max(start_ms + 100, start_ms + dur_ms)
                            cue_settings = ""
                            cue_id = ""
                            if bg_extra:
                                extra_lines = bg_extra.decode("utf-8", errors="replace").splitlines()
                                if extra_lines:
                                    cue_settings = extra_lines[0].strip()
                                if len(extra_lines) >= 2:
                                    cue_id = extra_lines[1].strip()
                            cues_by_tn[bg_tn].append((start_ms, end_ms, cue_id, cue_settings, text))
                    f.seek(send)
                else:
                    f.seek(send)
            f.seek(end)

    for tn, out_path in track_outputs.items():
        cues = cues_by_tn.get(tn) or []
        if not cues:
            continue
        cues.sort(key=lambda c: (c[0], c[1]))
        header = meta_by_tn[tn].get("codec_private", b"").decode("utf-8", errors="replace").strip()
        if not header.upper().startswith("WEBVTT"):
            header = "WEBVTT"
        lines = [header, ""]
        for start_ms, end_ms, cue_id, cue_settings, text in cues:
            if cue_id:
                lines.append(cue_id)
            timing = f"{_format_vtt_ts(start_ms)} --> {_format_vtt_ts(end_ms)}"
            if cue_settings:
                timing = f"{timing} {cue_settings}"
            lines.append(timing)
            lines.append(text)
            lines.append("")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(lines), encoding="utf-8")
        results[tn] = True

    return results
