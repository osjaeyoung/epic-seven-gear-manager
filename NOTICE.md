# 출처 및 배포 구성

| 구성요소 | 출처와 고지 |
| --- | --- |
| 프로젝트 및 장비 정리 백엔드 | [pelierze/EAB](https://github.com/pelierze/EAB)에서 가져온 코드와 프로젝트에서 추가·변경한 코드는 [GNU GPL 버전 3](LICENSE)으로 배포합니다. 백엔드의 [라이선스 사본](backend/LICENSE)을 함께 제공합니다. |
| 한국어 OCR 모델 | RapidAI의 RapidOCR 및 PaddleOCR 계열 모델. [모델 원본·체크섬](backend/assets/ocr/README.md)과 [Apache-2.0 라이선스](backend/assets/ocr/LICENSE-RapidOCR.txt)를 참고하세요. |
| Node.js | 실행 파일에 Node.js 런타임이 포함됩니다. [Node.js 및 번들 구성요소 라이선스](Node-LICENSE.txt)를 함께 제공합니다. |
| 영웅 및 장비 통계 | [Epic7Coach](https://epic7coach.com/heroes)의 영웅별 공개 착용·실레나 집계와 [Fribbels](https://github.com/fribbels/Fribbels-Epic-7-Optimizer)의 영웅 식별자·이름·기초 능력치를 대조했습니다. 사용한 버전은 [영웅 목록](engine/hero-index.json)에, 집계 출처와 날짜는 [장비 빌드](engine/extra-builds.json)에 기록합니다. 부옵 점수와 강화 기준은 이 프로그램의 계산 규칙입니다. |
| Python 및 배포 라이브러리 | 빌드 시 사용한 Python, Tcl/Tk, OpenCV, NumPy, Pillow, ONNX Runtime 등의 패키지 라이선스를 실행 파일의 **라이선스·소스** 메뉴에서 저장할 수 있습니다. |

`backend/images/gear_cleanup/`에는 게임 화면의 장비 UI를 식별하기 위한 이미지 조각이 들어 있습니다. 에픽세븐 및 Fribbels의 이름은 호환 대상을 식별하기 위해 사용합니다. 이 프로젝트는 비공식 도구입니다.
