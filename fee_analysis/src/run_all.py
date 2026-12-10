"""전체 파이프라인 한 번에 실행

실행:  python src/run_all.py            # 적재 → KNN → 회귀 → 신축 예측 → 추가 마트 → 검증
      python src/run_all.py --skip-load # DB 적재는 건너뛰고 분석·마트만 다시

추가 마트: src/marts/ 안의 mart_*.py (화면·챗봇 조회용 mart_report.py 포함) 를 파일 이름 순서대로 실행한다 (각 파일에 main() 필요).
load_db.py 는 테이블을 지우고 다시 만들기 때문에, 마트는 항상 이 순서로 다시 계산돼야 한다.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
STEPS = ["load_db.py", "knn.py", "regression.py", "predict.py"]


def run(script: Path, *args):
    print(f"\n===== {script.relative_to(SRC.parent)} {' '.join(args)} =====", flush=True)
    r = subprocess.run([sys.executable, str(script), *args], cwd=SRC.parent)
    if r.returncode != 0:
        sys.exit(f"실패: {script.name} (위 오류 확인). 이후 단계는 실행하지 않음")


def main():
    steps = STEPS[1:] if "--skip-load" in sys.argv else STEPS
    for s in steps:
        run(SRC / s)
    for m in sorted((SRC / "marts").glob("mart_*.py")):
        run(m)
    run(SRC / "load_db.py", "--check")


if __name__ == "__main__":
    main()
