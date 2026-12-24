"""판단 직전 화면을 보며 정답표를 적는 로컬 페이지를 만든다.

    python scripts/make_label_page.py 결과.json <세션 폴더> --split tune --annotator B --output <새 폴더>

index.html 을 브라우저로 열어 답을 고르고 저장하면 score_coach.py 가 읽는 JSON 이 내려받아진다.
화면에는 다른 플레이어가 보일 수 있으므로 저장소 안에는 만들지 않는다. 폴더를 공유하지 않는다.
AI 의 숫자와 조언은 페이지에 넣지 않는다.
"""

import argparse
import json
from pathlib import Path

import cv2

from chronos.evaluation.coach_labels import blank_sheet
from chronos.paths import ROOT
from chronos.recording.session_format import load_session
from chronos.vision.screen_observation import read_past_frames

BEFORE_MS = (1_600, 800, 0)  # 분석이 보는 구간과 같은 판단 전 2초 안

PAGE = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>코칭 정답표</title>
<style>
:root{color-scheme:light dark}
body{font:16px/1.6 system-ui,sans-serif;max-width:1100px;margin:0 auto;padding:24px}
section{border-top:1px solid #8886;padding:20px 0}
.shots{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.shots figure{margin:0}.shots img{width:100%;display:block}
figcaption{font-size:14px}
fieldset{border:0;padding:0;margin:14px 0}
legend{font-weight:600}
label{display:inline-block;margin-right:16px;padding:4px 0}
.row{display:grid;grid-template-columns:200px 1fr;align-items:center}
input[type=text]{width:100%;font:inherit;box-sizing:border-box}
button{font:inherit;padding:8px 18px}
[role=status]{white-space:pre-line}
@media(max-width:700px){.shots,.row{grid-template-columns:1fr}}
</style></head><body>
<h1>코칭 정답표</h1>
<p>각 장면의 화면만 보고 적으세요. 이 뒤에 무슨 일이 있었는지는 답에 쓰지 않습니다. 다른 사람과 상의하기 전에 저장하세요. 그림을 누르면 원본 크기로 열립니다.</p>
<main></main>
<button id="save">정답표 저장</button>
<p role="status"></p>
<script type="application/json" id="data">__DATA__</script>
<script>
const {sheet, images} = JSON.parse(document.getElementById('data').textContent);
const ACTIONS = {disengage:'안전한 쪽으로 빠지기', wait_for_allies:'아군 합류 기다리기', keep_distance:'거리를 두고 싸우기'};
const main = document.querySelector('main'), status = document.querySelector('[role=status]');
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
const radios = (name, title, options) => el('fieldset', {}, el('legend', {textContent: title}),
  ...options.map(([value, text]) => el('label', {}, el('input', {type:'radio', name, value}), ' ' + text)));
const clock = ms => Math.floor(ms/60000) + ':' + String(Math.floor(ms/1000)%60).padStart(2,'0');
sheet.scenes.forEach((s, i) => {
  const count = (lo) => [...Array(6 - lo).keys()].map(k => [String(k+lo), (k+lo) + '명']).concat([['unclear','셀 수 없음']]);
  const shots = el('div', {className:'shots'}, ...images[i].map(([src, text]) =>
    el('figure', {}, el('a', {href:src, target:'_blank'}, el('img', {src, alt:text})), el('figcaption', {textContent:text}))));
  const box = el('section', {}, el('h2', {textContent:`장면 ${i+1} · 게임 ${clock(s.decision_ms)}`}),
    images[i].length ? shots : el('p', {textContent:'시각이 검증된 화면이 없습니다. 이 장면은 비워 두세요.'}));
  if (images[i].length) {
    box.append(radios(`ally${i}`, '화면에 보인 아군 (나 포함)', count(0)), radios(`enemy${i}`, '화면에 보인 적', count(0)),
      radios(`hold${i}`, '이 화면만으로 조언할 수 있나요?', [['false','조언할 수 있음'],['true','정보가 부족해 보류']]));
    const f = el('fieldset', {}, el('legend', {textContent:'행동별 평가'}));
    for (const [a, text] of Object.entries(ACTIONS)) f.append(el('div', {className:'row', role:'radiogroup', ariaLabel:text}, el('span', {textContent:text}),
      el('div', {}, ...[['good','좋음'],['','애매함'],['bad','나쁨']].map(([v, t]) =>
        el('label', {}, el('input', {type:'radio', name:`${a}${i}`, value:v, checked:v===''}), ' ' + t)))));
    box.append(f, el('label', {htmlFor:`note${i}`, textContent:'메모 (선택)'}), el('input', {type:'text', id:`note${i}`}));
  }
  main.append(box);
});
const pick = name => document.querySelector(`input[name="${name}"]:checked`)?.value;
document.getElementById('save').onclick = () => {
  const problems = [];
  const scenes = sheet.scenes.map((s, i) => {
    if (!images[i].length) return s;
    const out = {...s, unclear:[], good_actions:[], bad_actions:[], note:document.getElementById(`note${i}`).value};
    const hold = pick(`hold${i}`), counts = {ally_count:pick(`ally${i}`), enemy_count:pick(`enemy${i}`)};
    for (const [k, v] of Object.entries(counts)) { if (v === 'unclear') out.unclear.push(k); else out[k] = v === undefined ? null : Number(v); }
    for (const a of Object.keys(ACTIONS)) { const v = pick(`${a}${i}`); if (v) out[v + '_actions'].push(a); }
    out.should_hold = hold === undefined ? null : hold === 'true';
    if (hold === undefined || Object.values(counts).includes(undefined)) problems.push(`장면 ${i+1}: 인원수와 조언 가능 여부를 고르세요.`);
    else if (out.should_hold && out.good_actions.length) problems.push(`장면 ${i+1}: 보류라면 좋은 행동을 고를 수 없습니다.`);
    else if (!out.should_hold && !out.good_actions.length) problems.push(`장면 ${i+1}: 좋은 행동을 하나 이상 고르세요.`);
    return out;
  });
  if (problems.length) { status.textContent = problems.join('\\n'); return; }
  const url = URL.createObjectURL(new Blob([JSON.stringify({...sheet, scenes}, null, 2)], {type:'application/json'}));
  el('a', {href:url, download:`${sheet.session_id}_${sheet.split}_${sheet.annotator}.json`}).click();
  status.textContent = '정답표를 내려받았습니다.';
};
</script></body></html>
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("result", type=Path)
    ap.add_argument("session", type=Path)
    ap.add_argument("--split", choices=("tune", "test"), required=True)
    ap.add_argument("--annotator", required=True)
    ap.add_argument("--output", type=Path, required=True, help="저장소 밖의 새 폴더")
    args = ap.parse_args(argv)
    if args.output.resolve().is_relative_to(ROOT):
        ap.error("화면 그림은 저장소 안에 만들 수 없습니다")
    if args.output.exists():
        ap.error("이미 있는 폴더에는 만들지 않습니다")
    session = load_session(args.session)
    result = json.loads(args.result.read_text(encoding="utf-8"))
    if result["session_id"] != session.session_id:
        ap.error("분석 결과와 세션이 다릅니다")
    sheet = blank_sheet(result, args.split, args.annotator)
    video = args.session / Path(session.video.relative_path).name

    args.output.mkdir(parents=True)
    images = []
    for n, scene in enumerate(sheet.scenes, 1):
        shots = []
        if scene.decision_video_ms is not None:
            at = [max(0, scene.decision_video_ms - b) for b in BEFORE_MS]
            for ms, frame in read_past_frames(video, sorted(set(at))):
                name = f"scene{n}_{len(shots) + 1}.jpg"
                ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
                if not ok:
                    raise RuntimeError("그림 저장 실패")
                (args.output / name).write_bytes(data.tobytes())
                before = (scene.decision_video_ms - ms) / 1000
                text = f"판단 {before:.1f}초 전" if before else "판단 시점"
                shots.append([name, text])
        images.append(shots)
    data = {"sheet": sheet.model_dump(mode="json"), "images": images}
    # 스크립트 태그 안에 넣으므로 '<' 를 그대로 두지 않는다
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    (args.output / "index.html").write_text(
        PAGE.replace("__DATA__", text), encoding="utf-8"
    )
    print(args.output / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
