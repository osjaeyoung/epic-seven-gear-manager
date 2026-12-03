"""Read and operate the equipment-management filters in a 1280×720 RGB client."""
from functools import lru_cache
import time

import cv2
import numpy as np
from PIL import Image

from .calibration import TEMPLATE_DIR, normalize_frame
from .live_vision import SET_LABELS, _reference_strip

ALL = "All"
_FIELDS = dict(set=(753, 165), main=(753, 213), sub1=(936, 165),
               sub2=(936, 213), sub3=(1100, 165), sub4=(1100, 213))
_STATS = (ALL, "Attack", "Defense", "Health", "AttackPercent", "DefensePercent",
          "HealthPercent", "Speed", "CriticalHitChancePercent", "CriticalHitDamagePercent",
          "EffectivenessPercent", "EffectResistancePercent")
_STAT_POINTS = dict(zip(_STATS, ((x, y) for x in (654, 964) for y in (268, 316, 364, 412, 460, 508))))
_OUTSIDE = (720, 120)
_TRANSITION_SECONDS = 1.2
_FIELD_LABEL = dict(main="주옵", sub1="부옵 1", sub2="부옵 2", sub3="부옵 3", sub4="부옵 4")
_STAT_LABEL = dict(zip(_STATS, ("전체", "깡공", "깡방", "깡생", "공%", "방%",
                               "생%", "속도", "치확", "치피", "효적", "효저")))


class EquipFilterError(RuntimeError):
    """A filter transition could not be verified; the list must not be scanned."""


class EquipFilterUnavailable(EquipFilterError):
    """The desired option could not be located and the menu was safely closed."""


@lru_cache(maxsize=1)
def _stat_atlas():
    with Image.open(TEMPLATE_DIR / "equip_filter_stat_shapes.png") as image:
        return np.hsplit(np.asarray(image.convert("L")), len(_STATS)-1)


@lru_cache(maxsize=1)
def _effectiveness_badge():
    with Image.open(TEMPLATE_DIR / "equip_toolbar_effectiveness.png") as image:
        return np.asarray(image.convert("L"))


def _field_glyph(rgb, x, y, *, light=False, ink_limit=120):
    crop = rgb[y-16:y+17, x-15:x+16]
    if light:
        # On the selected white menu row, the icon changes to black.
        # Saturated green identifies the percent modifier in both themes.
        mask = (crop.max(2) < ink_limit) | (crop[:,:,1].astype(int) - crop[:,:,0] > 48)
    else:
        mask = (crop.min(2) > 132) | ((crop[:,:,1] > 125) & (crop[:,:,1].astype(int)-crop[:,:,0] > 55))
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    shape = mask[ys.min():ys.max()+1,xs.min():xs.max()+1]
    h,w = shape.shape
    if not (12 <= w <= 29 and 12 <= h <= 29):
        return None
    # The unfiltered icon is a filled rectangular badge. Only its perimeter
    # is used; the letters inside the badge do not enter the recognizer.
    if (23 <= w <= 27 and 24 <= h <= 27 and shape[1:3,3:-3].mean() > .91
            and shape[-3:-1,3:-3].mean() > .91 and shape[4:-4,:2].mean() > .80):
        return ALL
    norm = cv2.resize(np.uint8(shape)*255, (28,28), interpolation=cv2.INTER_AREA)
    scores = [cv2.matchTemplate(norm, t, cv2.TM_CCOEFF_NORMED).item() for t in _stat_atlas()]
    # The 20px effectiveness badge has a different inner ring from the menu
    # icon. The old 0.75 match rejected a real, successfully applied filter.
    effectiveness = _STATS.index("EffectivenessPercent") - 1
    scores[effectiveness] = max(scores[effectiveness], cv2.matchTemplate(
        norm, _effectiveness_badge(), cv2.TM_CCOEFF_NORMED).item())
    order = np.argsort(scores)
    best, second = order[-1], order[-2]
    if scores[best] >= .78 and scores[best] - scores[second] >= .09:
        return _STATS[best+1]
    return None


@lru_cache(maxsize=1)
def _set_templates():
    atlas = {}
    for label, template in zip(SET_LABELS, _reference_strip("inventory_set_glyphs", len(SET_LABELS))):
        atlas.setdefault(label, []).extend(cv2.resize(template, (s,s)) for s in (18,19,20,21))
    return atlas


def _best_emblem(region):
    scores = {name: max(cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))[1]
                        for template in samples) for name, samples in _set_templates().items()}
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    if scores[best] >= .78 and scores[best] - scores[second] >= .12:
        return best
    return None


def read_equip_filters(frame):
    """Current toolbar badges. All=unfiltered, None=unknown or unrecognized."""
    rgb, _ = normalize_frame(np.asarray(frame))
    result = {}
    for name,(x,y) in _FIELDS.items():
        bright = np.median(rgb[y+10:y+13,x+62:x+69].min(2)) > 210
        result[name] = _field_glyph(rgb, x, y, light=bright)
    if result["set"] != ALL:
        x, y = _FIELDS["set"]
        result["set"] = _best_emblem(rgb[y-16:y+17, x-16:x+17])
    return result


def _option_at(rgb, x, y):
    back = np.median(rgb[y-5:y+6, x+195:x+206], axis=(0,1))
    if np.max(back) < 30:
        light = False
    elif np.min(back) > 210:
        light = True
    elif (x,y) == _STAT_POINTS[ALL] and 65 <= np.min(back) <= np.max(back) <= 110:
        # Once a real option is selected, the reset row becomes grey with
        # black ink while the selected option remains bright white.
        name = _field_glyph(rgb,x,y,light=True,ink_limit=back.min()*.5)
        return (ALL,False) if name==ALL else None
    else:
        return None
    return _field_glyph(rgb, x, y, light=light), light


def _stat_row(rgb, label):
    rows = []
    for point in _STAT_POINTS.values():
        option = _option_at(rgb, *point)
        if option and option[0] == label:
            rows.append((point, option[1]))
    return rows[0] if len(rows) == 1 else None


def _selected_stat(rgb):
    """Locate the one highlighted menu row, with the real menu grid as a second witness."""
    selected = []
    aligned = 0
    for label, point in _STAT_POINTS.items():
        option = _option_at(rgb, *point)
        if option is None:
            continue
        name, highlighted = option
        if name == label:
            aligned += 1
        if highlighted:
            selected.append((label, name))
    if len(selected) == 1 and aligned >= 8:
        position, name = selected[0]
        if name in (None, position):
            return position
    return None


def _set_row(rgb, label):
    """Locate the entire requested emblem in the visible, scrollable menu."""
    if label not in _set_templates():
        return None
    hits = []
    for x in (165,465):
        region = rgb[143:645,x-14:x+15]
        for t in _set_templates()[label]:
            _, score, _, (dx,dy) = cv2.minMaxLoc(cv2.matchTemplate(region,t,cv2.TM_CCOEFF_NORMED))
            hits.append((score, x-14+dx+t.shape[1]//2, 143+dy+t.shape[0]//2))
    score,x,y = max(hits)
    if score < .78 or not 147 <= y <= 634:
        return None
    if _best_emblem(rgb[y-15:y+16,x-15:x+16]) != label:
        return None
    checkbox = 129 if x < 300 else 430
    return (checkbox, y)


def _checked(rgb, point):
    x,y = point
    tile = rgb[y-10:y+11,x-10:x+11].astype(np.int32)
    return ((tile[:,:,1] > 105) & (tile[:,:,1]-tile[:,:,0] > 43)
            & (tile[:,:,1]-tile[:,:,2] > 55)).sum() > 17


class _Controls:
    def __init__(self, port, hero, slot, cancelled):
        self.port = port
        self.hero = "".join(hero.split())
        self.slot = slot
        self.cancelled = cancelled or (lambda: False)

    def take(self, *states):
        # Frames can still show the previous menu after PostMessage succeeds.
        # Wait for the transition without issuing a second click.
        deadline = time.monotonic() + _TRANSITION_SECONDS
        while True:
            if self.cancelled():
                raise EquipFilterError("필터 설정을 중지했습니다.")
            view = self.port.capture()
            name = "".join((view.get("hero") or "").split())
            tab, state = view.get("slot"), view.get("state")
            if (name and name != self.hero) or (tab and tab != self.slot):
                raise EquipFilterError(f"필터 설정 중 영웅·부위 변경 · {name or '?'} / {tab or '?'}")
            if state == "preview" or (state == "ready" and (view.get("dirty_slots") != [] or view.get("change_active") is not False)):
                raise EquipFilterError("필터 설정 중 변경 대기 장비가 발견되었습니다.")
            if state in states and name == self.hero and tab == self.slot and view.get("_frame") is not None:
                return state, normalize_frame(np.asarray(view["_frame"]))[0]
            if time.monotonic() >= deadline:
                raise EquipFilterError(f"필터 전환 확인 시간 초과 · 요청 {'/'.join(states)} · 판독 {state or '?'} / {name or '?'} / {tab or '?'}")
            time.sleep(.08)

    def click(self, point):
        if self.cancelled():
            raise EquipFilterError("필터 설정을 중지했습니다.")
        self.port.click(tuple(map(int,point)))

    def ready(self):
        return self.take("ready")[1]

    def open(self, field):
        self.ready()
        self.click(_FIELDS[field])
        state = "set_filter" if field == "set" else "main_filter" if field == "main" else "sub_filter"
        rgb = self.take(state)[1]
        if field != "set":
            x,y = _FIELDS[field]
            right = 890 if field == "main" else 1064 if field in ("sub1","sub2") else 1223
            # The trigger that opened this menu has a white background.
            if rgb[y-2:y+3,right-2:right+3].min() < 203:
                raise EquipFilterError("요청한 능력치 필터가 열렸는지 확인할 수 없습니다.")
        return rgb

    def close(self, state):
        self.take(state)
        self.click(_OUTSIDE)
        return self.ready()

    def search_set(self, label):
        for down in (False, True):
            previous = None
            for _ in range(14):
                rgb = self.take("set_filter")[1]
                if label == ALL:
                    row = _set_row(rgb, "AttackSet")
                    if row and abs(row[1] - 217) <= 3:
                        return (129,165), rgb
                else:
                    row = _set_row(rgb, label)
                    if row:
                        return row, rgb
                strip = rgb[185:628,145:181].tobytes()
                if strip == previous:
                    break
                previous = strip
                if self.cancelled():
                    raise EquipFilterError("필터 설정을 중지했습니다.")
                self.port.wheel_at((360, 440),down)
            if label == ALL:
                break
        self.close("set_filter")
        raise EquipFilterUnavailable(f"세트 필터에서 {label} 아이콘을 찾을 수 없습니다.")

    def apply_set(self, desired):
        # A single badge may stand for multiple checked sets. Clearing through
        # the menu also handles previous checks below its visible scroll area.
        if desired == ALL and read_equip_filters(self.ready())["set"] == ALL:
            return
        self.open("set")
        all_point, rgb = self.search_set(ALL)
        if not _checked(rgb, all_point):
            self.click(all_point)
            state, rgb = self.take("ready","set_filter")
            if state == "ready":
                rgb = self.open("set")
            all_point, rgb = self.search_set(ALL)
            if not _checked(rgb, all_point):
                raise EquipFilterError("기존 세트 필터의 해제를 확인할 수 없습니다.")
        if desired != ALL:
            point,rgb = self.search_set(desired)
            if _checked(rgb, point):
                raise EquipFilterError("전체와 개별 세트의 선택 표시가 동시에 감지되었습니다.")
            self.click(point)
            state, rgb = self.take("ready", "set_filter")
            if state == "ready":
                rgb = self.open("set")
            point, rgb = self.search_set(desired)
            if not _checked(rgb,point):
                raise EquipFilterError("목표 세트가 선택되지 않았습니다.")
        rgb = self.close("set_filter")
        # Both a unique selected menu checkbox and the final toolbar emblem
        # must agree before advancing to the stat controls.
        if read_equip_filters(rgb)["set"] != desired:
            raise EquipFilterError("세트 설정 후 필터 아이콘이 일치하지 않습니다.")

    def apply_stat(self, field, desired):
        if read_equip_filters(self.ready())[field] == desired:
            return
        rgb = self.open(field)
        row = _stat_row(rgb,desired)
        state = "main_filter" if field == "main" else "sub_filter"
        if row is None:
            self.close(state)
            raise EquipFilterUnavailable(f"{_FIELD_LABEL[field]} 메뉴에서 {_STAT_LABEL[desired]} 아이콘을 확인할 수 없습니다.")
        if not row[1]:
            self.click(row[0])
            deadline = time.monotonic() + _TRANSITION_SECONDS
            while True:
                menu, rgb = self.take("ready",state)
                if menu == "ready":
                    break
                selected = _selected_stat(rgb)
                if selected == desired:
                    rgb = self.close(state)
                    break
                if time.monotonic() >= deadline:
                    self.close(state)
                    raise EquipFilterUnavailable(f"{_FIELD_LABEL[field]} 클릭 후 메뉴 선택 · 요청 {_STAT_LABEL[desired]} / 판독 {_STAT_LABEL.get(selected, '미확인')}")
                time.sleep(.08)
        else:
            rgb = self.close(state)
        if read_equip_filters(rgb)[field] != desired:
            self.confirm_stat(field, desired, rgb)

    def confirm_stat(self, field, desired, ready):
        # Compact toolbar glyphs differ from their full-size popup versions.
        # Reopening this exact field and reading its selected row also handles
        # an unreadable glyph without assuming that the click succeeded.
        icon = read_equip_filters(ready)[field]
        state = "main_filter" if field == "main" else "sub_filter"
        menu = self.open(field)
        selected = _selected_stat(menu)
        self.close(state)
        if selected != desired:
            raise EquipFilterUnavailable(
                f"{_FIELD_LABEL[field]} 확인 · 요청 {_STAT_LABEL[desired]} / 툴바 {_STAT_LABEL.get(icon, '미확인')} / 메뉴 {_STAT_LABEL.get(selected, '미확인')}")


def apply_equip_filters(port, hero, slot, *, item_set, main=None, substats=(), cancelled=None):
    """Set exact membership filters. Substat positions are interchangeable."""
    desired = tuple(substats)
    if (item_set is not None and item_set not in _set_templates()
            or main is not None and main not in _STATS[1:] or len(desired)>4
            or len(set(desired)) != len(desired) or any(d not in _STATS[1:] for d in desired)):
        raise EquipFilterUnavailable("지원하지 않는 장비 필터가 지정되었습니다.")
    ui = _Controls(port, hero, slot, cancelled)
    ui.apply_set(item_set or ALL)
    ui.apply_stat("main", main or ALL)
    current = read_equip_filters(ui.ready())
    fields = [name for name in _FIELDS if name.startswith("sub")]
    missing = list(desired)
    free = []
    expected = {}
    for field in fields:
        if current[field] in missing:
            missing.remove(current[field])
            expected[field] = current[field]
        else:
            free.append(field)
            expected[field] = ALL
            if current[field] != ALL:
                ui.apply_stat(field, ALL)
    for field,target in zip(free,missing):
        ui.apply_stat(field,target)
        expected[field] = target
    final = read_equip_filters(ui.ready())
    if final["set"] != (item_set or ALL):
        raise EquipFilterUnavailable(f"최종 세트 확인 · 요청 {item_set or ALL} / 판독 {final['set'] or '미확인'}")
    for field,wanted in {"main":main or ALL, **expected}.items():
        if final[field] != wanted:
            ui.confirm_stat(field, wanted, ui.ready())
