# 개발용 스크립트

- `export_sweep.js`, `sweep.js`, `solver.js`: 동선 계산 (node). `node dev/export_sweep.js` → `data/plans/`
- `build_kibo_spawns.py`, `src/kibo_<지역>.txt`: promilia.wiki 지도 데이터에서 추린 포획 가능 야생 키보 스포너(20m 병합, `x,z,y,개수`)를 `data/<지역>_kibo.json`으로 변환하던 스크립트 (원본 저장소 기준 경로라 그대로는 실행되지 않음, 참고용)
