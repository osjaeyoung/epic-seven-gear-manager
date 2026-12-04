# 에픽세븐 장비관리

Fribbels에서 내보낸 장비 파일을 읽어 강화 후보와 정리 후보를 보여 주는 Windows 64비트용 비공식 도구입니다. 판정만 이용할 수 있고, 게임의 장비 인벤토리를 열면 화면 인식으로 정리 대상을 찾을 수도 있습니다.

## 처음 사용하기

[게임 필터 예시와 수동 판매 반영을 포함한 사용법](사용법.md)

1. [최신 Windows 배포판](https://github.com/osjaeyoung/epic-seven-gear-manager/releases/latest)에서 `EpicSevenGearManager.exe`를 내려받습니다. 실행 파일에는 Python과 Node.js가 포함되어 있습니다.
2. Fribbels에서 최신 장비 목록을 내보냅니다. 프로그램을 열고 **파일 선택…**에서 내보낸 `gear.txt` 또는 JSON 파일을 선택합니다.
3. **장비 판정**을 누른 뒤 **판정 이유 보기 (HTML)**에서 영웅 역할과 옵션 조합, 유지·강화·정리 근거를 확인합니다. 판정 설정을 변경하면 같은 파일로 다시 판정할 수 있습니다.
4. 게임에서 정리할 때는 **장비 정리 열기**를 선택하고 창에 표시된 인벤토리 필터를 맞춥니다. 기본 모드인 **선택만**을 사용하면 게임에서 체크된 장비를 확인한 뒤 직접 판매할 수 있습니다. **자동 판매**를 선택하면 프로그램이 검증한 장비를 묶어서 판매합니다.

결과와 처리 기록은 Windows 사용자별 `%LOCALAPPDATA%\EpicSevenGearManager`에 저장됩니다. 인식과 판정은 PC에서 실행됩니다. 업데이트 정책이 설정된 배포본은 실행 시 정책을 조회하고, 필수 버전 안내에서 사용자가 동의하면 릴리스 페이지를 엽니다.

## 내 영웅의 장비 기준 확인하기

판정 HTML의 **판정 기준 → 영웅별 장비 기준**에서 영웅을 검색하면 세트, 목걸이·반지·신발 주옵, 주력·보조 부옵과 강화 시험 적용 여부를 볼 수 있습니다. 한국어·영어 이름과 영웅 코드를 지원합니다. **보유** 표시는 불러온 GEAR에서 확인한 영웅입니다.

개별 설정 빌드와 공개 착용 통계에서 도출한 빌드를 함께 수록합니다. 통계형의 스탯은 실제 업로드 표본의 중앙값입니다. 개별 부위의 주옵과 부옵 우선순위는 그 수치에서 추정합니다. 표본이 적거나 스킬만으로 제안한 빌드는 완성품 보관을 검토할 때 참고합니다. [에픽코치 영웅 목록](https://epic7coach.com/heroes) · [Fribbels 영웅 데이터](https://github.com/fribbels/Fribbels-Epic-7-Optimizer/tree/master/data/cache)

## 받은 파일 확인하기

GitHub Actions가 해당 버전의 공개 소스에서 EXE를 빌드합니다. GitHub CLI가 설치된 PC에서는 다음 명령으로 다운로드한 EXE가 이 저장소에서 빌드됐는지 확인할 수 있습니다.

```powershell
gh attestation verify .\EpicSevenGearManager.exe --repo osjaeyoung/epic-seven-gear-manager
```

같은 릴리스의 `Defender-scan.txt`에는 해당 EXE의 검사 상태가 기록됩니다. `NOT SCANNED`는 검사 환경에서 Defender를 사용할 수 없었다는 뜻입니다.

같은 릴리스의 `SHA256SUMS.txt`에서 실행 파일의 SHA-256 값을 확인할 수 있습니다. 내려받은 파일이 있는 폴더에서 PowerShell로 다음 명령을 실행하세요.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath ".\EpicSevenGearManager.exe"
```

SHA-256이 같으면 게시된 파일과 내려받은 파일의 내용이 같습니다. 코드가 수행하는 작업은 저장소에서 검토할 수 있습니다. 배포본의 **라이선스·소스** 버튼으로 그 버전에 포함된 소스와 제삼자 고지를 저장할 수 있습니다. 직접 빌드하려면 [Windows 빌드 방법](BUILD.md)을 참고하세요.

## 출처와 라이선스

[pelierze/EAB](https://github.com/pelierze/EAB)의 Windows 창 탐색·입력 코드를 기반으로 장비 판정 엔진, 장비 화면 판독, 사용자 인터페이스를 결합했습니다. 프로젝트 코드는 [GNU GPL 버전 3](LICENSE)에 따라 배포됩니다. [외부 구성요소와 출처](NOTICE.md)에서 OCR 모델과 런타임 정보를 확인할 수 있습니다.
