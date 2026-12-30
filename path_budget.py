"""
윈도우 경로 길이 한도(MAX_PATH, 260자)를 넘지 않게 폴더/파일 이름을 줄인다(v0.22.0).

[전체 이미지 내보내기]는 "<원본 이름>" 폴더를 만들고 그 안에 "<원본 이름> - p001.jpg"를 쓴다. 원본 이름이 길면 이름이 경로에 두 번
들어가 전체 경로가 260자를 넘을 수 있고, 윈도우는 그 파일을 만들지 못한다(선택 내보내기는 폴더를 만들지 않아 더 짧다).

- 길이는 윈도우가 세는 방식(UTF-16 단위)으로 센다. 한글/일본어는 한 자, 이모지 등은 두 자.
- 이름을 줄일 때는 앞부분과 끝부분(쪽 번호 " - p001", "_2" 등)을 남기고 가운데를 "~"로 줄인다. 확장자는 그대로.
- 줄인 뒤 겹치는 이름은 부르는 쪽(name_codec.unique_name)이 " (1)"을 붙인다 - 그 몫으로 여유를 남겨 둔다.
"""
from __future__ import annotations

import os

PATH_LIMIT = 250        # 파일 전체 경로 최대(260에서 " (12)" 같은 번호와 확장자 바뀜 몫을 뺌)
DIR_LIMIT = 200         # 새로 만들 폴더 경로 최대(폴더 만들기 한도 248보다 작게, 안에 쓸 파일 이름 몫을 남김)
MIN_FILE_ROOM = 40      # 폴더 이름을 줄여서라도 파일 이름에 남겨 둘 최소 길이
MIN_NAME = 8            # 아무리 줄여도 남길 이름 길이
TAIL = 16               # 줄일 때 끝에서 남길 길이(쪽 번호 등)
MARK = "~"


def units(s: str) -> int:
    """윈도우가 세는 경로 길이(UTF-16 단위 수)."""
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def _cut(s: str, room: int) -> str:
    """앞에서부터 room 단위까지(이모지를 반으로 자르지 않게 글자 단위로)."""
    out, used = [], 0
    for ch in s:
        u = units(ch)
        if used + u > room:
            break
        out.append(ch)
        used += u
    return "".join(out)


def shorten_stem(stem: str, room: int) -> str:
    """stem을 room 단위 이하로: 앞부분 + "~" + 끝 TAIL자. 이미 짧으면 그대로."""
    room = max(room, MIN_NAME)
    if units(stem) <= room:
        return stem
    tail = stem[-TAIL:] if room > TAIL * 2 + 4 else ""
    head = _cut(stem, room - units(tail) - units(MARK))
    return (head.rstrip(" .") + MARK + tail) if tail else _cut(stem, room).rstrip(" .")


def fit_name(name: str, room: int) -> str:
    """파일 이름(확장자 포함)을 room 단위 이하로. 확장자는 보존."""
    if units(name) <= room:
        return name
    stem, ext = os.path.splitext(name)
    return shorten_stem(stem, room - units(ext)) + ext


def name_room(folder: str) -> int:
    """folder 안에 쓸 파일 이름이 가질 수 있는 최대 길이."""
    return max(PATH_LIMIT - units(os.path.join(folder, "")), MIN_NAME)


def fit_folder(parent: str, name: str) -> str:
    """parent 안에 새로 만들 폴더 이름을 줄인다. 폴더 경로가 DIR_LIMIT 이하이고, 안에 MIN_FILE_ROOM 길이의 파일 이름이
    들어갈 수 있게. " (1)" 번호 몫(5)을 남긴다."""
    base = units(os.path.join(parent, ""))
    room = min(DIR_LIMIT, PATH_LIMIT - 1 - MIN_FILE_ROOM) - base - 5
    return shorten_stem(name, room)
