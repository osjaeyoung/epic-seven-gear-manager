"""Offline screenshot-to-export inspection; deliberately no click or sale path.

python -m src.gear_cleanup --images a.png b.png --gear gear.txt --output output_dir
"""
from __future__ import annotations

import argparse
import html
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .calibration import normalize_frame, observe_screen
from .matching import load_export, match_observation
from .reader import GearDetailReader

ROOT = Path(__file__).resolve().parents[2]
TYPE_LABELS = {
    "Attack": "공격력", "AttackPercent": "공격력 %", "Defense": "방어력",
    "DefensePercent": "방어력 %", "Health": "생명력", "HealthPercent": "생명력 %",
    "Speed": "속도", "CriticalHitDamagePercent": "치명피해 %",
    "CriticalHitChancePercent": "치명확률 %", "EffectivenessPercent": "효과적중 %",
    "EffectResistancePercent": "효과저항 %",
}
STATE_LABELS = {"inventory": "장비 목록", "selected_detail": "선택된 장비 상세",
                "filters": "필터 설정", "set_filter": "세트 필터",
                "stat_filter": "능력치 필터", "main_filter": "능력치 필터",
                "sub_filter": "능력치 필터", "unknown": "미확인 화면"}
FIELD_LABELS = {"slot": "부위", "set": "세트", "rarity": "등급", "level": "레벨",
                "enhance": "강화 단계", "equipment_score": "인게임 장비 점수"}
VALUE_LABELS = {"Weapon": "무기", "Armor": "갑옷", "Helmet": "투구", "Necklace": "목걸이",
                "Ring": "반지", "Boots": "신발", "CriticalSet": "치명", "SpeedSet": "속도",
                "Epic": "전설", "Heroic": "영웅", "Rare": "희귀", "Good": "고급", "Normal": "일반"}


def escape(value):
    return html.escape(str(value), quote=True)


def render_report(results, source, output):
    cards = []
    for entry in results:
        observation, match, scene = entry.get("observation", {}), entry.get("match", {}), entry.get("scene", {})
        rows = []
        for key in ("slot", "set", "rarity", "level", "enhance", "equipment_score"):
            if key in observation:
                value = observation[key]
                value = VALUE_LABELS.get(value, value)
                if key == "enhance":
                    value = "+" + str(value)
                rows.append(f"<tr><th>{escape(FIELD_LABELS[key])}</th><td>{escape(value)}</td></tr>")
        for kind, stat in [("주옵", observation.get("main"))] + [("부옵", s) for s in observation.get("substats", [])]:
            if stat:
                rows.append(f"<tr><th>{kind} · {escape(TYPE_LABELS.get(stat['type'],stat['type']))}</th><td>{escape(stat['value'])}</td></tr>")
        status = "장비 상세가 가려져 판독하지 않음" if not scene.get("can_read_detail") else "판독 불완전"
        if observation.get("complete"):
            status = "옵션 판독 완료"
        if match.get("status") == "unique":
            status += " · 파일 내 일치 장비 1개"
        elif match.get("status") == "ambiguous":
            status += " · 중복 후보, 자동 대상 지정 불가"
        elif match.get("status") == "unmatched":
            status += " · 파일 내 일치 장비 없음"
        errors = entry.get("errors", []) + observation.get("errors", []) + match.get("errors", [])
        image = f'<img src="{escape(entry["preview"])}" alt="판독 대상과 장비 칸 표시">' if entry.get("preview") else ""
        candidates = f'<p>일치 후보 ID: <code>{escape(match.get("candidate_ids",[]))}</code></p>' if match.get("candidate_ids") else ""
        cards.append(f'''<section><h2>{escape(entry['name'])} — {escape(STATE_LABELS.get(scene.get('state'),scene.get('state','오류')))}</h2>
        <p class="status">{escape(status)}</p>{image}<table>{''.join(rows)}</table>{candidates}
        <p>{escape('; '.join(errors))}</p><details><summary>판독 근거와 좌표</summary><pre>{escape(json.dumps(entry,ensure_ascii=False,indent=2))}</pre></details></section>''')
    source_summary = ({k: source[k] for k in ("path", "sha256", "mtime", "item_count") if k in source}
                      if source else {"status": "장비 파일 미지정"})
    document = f'''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>장비 정리 · 장비 화면 인식</title><style>
    body{{font-family:system-ui,sans-serif;background:#0d1420;color:#edf2f8;max-width:1100px;margin:32px auto;padding:0 20px;line-height:1.65}}
    h1{{font-size:28px}}h2{{font-size:19px}}section{{background:#172231;padding:22px;margin:22px 0;border-radius:12px}}
    .notice{{border-left:4px solid #e4b35c;padding:14px 18px;background:#27251e}}.status{{color:#8edac5}}img{{max-width:100%;border-radius:8px}}
    table{{border-collapse:collapse;margin-top:12px;width:100%}}th,td{{text-align:left;padding:6px;border-bottom:1px solid #334254}}
    th{{width:50%}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}}summary{{cursor:pointer}}code{{color:#aacffa}}</style>
    <h1>장비 화면 인식 시제품</h1><p>제공된 캡처의 화면 구분 · 상세 옵션 판독 · 내보낸 장비 파일 대조</p>
    <div class="notice"><strong>게임 입력·선택·판매·추출 기능이 없는 읽기 전용 검증판입니다.</strong><br>
    보관/정리 판정은 수행하지 않았습니다. 파일에서 일치해도 현재 인벤토리와 동기화됐다는 뜻은 아닙니다.
    잠금·착용·변환 상태는 아직 확인하지 않으며, 중복 또는 판독 실패는 자동 대상으로 쓸 수 없습니다.<br>
    현재 자료는 상세 화면 1장과 목록/필터 5장입니다. 인식률을 전체 장비에 일반화할 수 없습니다.
    기존 export의 +15 미만 장비는 강화 단계·주옵이 손실 변환되어 정확 대조에서 제외합니다.</div>
    <details><summary>원본 장비 파일 정보</summary><pre>{escape(json.dumps(source_summary,ensure_ascii=False,indent=2))}</pre></details>
    {''.join(cards)}<p>생성: {escape(datetime.now().astimezone().isoformat(timespec='seconds'))}</p></html>'''
    (output / "index.html").write_text(document, encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline gear screenshot inspection; never clicks the game")
    parser.add_argument("--images", nargs="+", type=Path, required=True)
    parser.add_argument("--gear", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = load_export(args.gear) if args.gear else None
    reader = GearDetailReader()
    results = []
    for index, path in enumerate(args.images):
        entry = {"name": path.name, "path": str(path.resolve()), "errors": [], "execution_allowed": False}
        try:
            frame = np.array(Image.open(path).convert("RGB"))
            client, metadata = normalize_frame(frame)
            scene = observe_screen(client)
            entry.update(calibration=metadata, scene=scene)
            observation = reader.read(client, scene)
            entry["observation"] = observation
            if source:
                entry["match"] = match_observation(observation, source)
            preview = Image.fromarray(client.copy())
            draw = ImageDraw.Draw(preview)
            for box in scene.get("grid_boxes", []):
                draw.rectangle(tuple(box), outline="#49b8cf", width=2)
            if scene.get("can_read_detail"):
                draw.rectangle((870,150,1230,610), outline="#e9c66d", width=2)
            entry["preview"] = f"{index + 1:02d}-preview.png"
            preview.save(output / entry["preview"])
        except Exception as error:
            entry["errors"].append(type(error).__name__ + ": " + str(error))
        results.append(entry)
    data = {"schema_version": 1, "mode": "offline_snapshot_only", "execution_allowed": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": {k:v for k,v in (source or {}).items() if k != "items"}, "screens": results}
    (output / "results.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    render_report(results, source, output)
    print(str(output / "index.html"))
    return 1 if any(x["errors"] for x in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
