# Windows 배포판 빌드

이 소스는 Windows x64 전용 에픽세븐 장비 관리 도구입니다. 변경된 EAB 코드와 이를 사용하는 이 애플리케이션은 GNU GPL 버전 3으로 배포합니다. 원본 프로젝트는 https://github.com/pelierze/EAB 입니다. 함께 배포하는 구성요소의 고지는 앱의 라이선스 모음에 있습니다.

소스 ZIP을 풀면 Python과 Node 소스, backend 폴더에 인식 템플릿과 백엔드가 들어 있습니다. 64비트 Windows에서 Python 3.12(기본 Tcl/Tk 포함), Node.js 24 x64를 설치하고 아래 명령을 실행하세요. 외부 런타임과 Python 라이브러리는 빌드할 때 설치하며 수신자는 설치할 필요가 없습니다.

```
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.venv\Scripts\python.exe build.py
```

결과물은 dist/에픽세븐 장비관리.exe 입니다. 빌드는 공개판에 필요한 파일만 담습니다. GEAR, 판정 결과, 설정, 판매·화면 기록은 배포 데이터에 포함하지 않습니다. 필수 업데이트 정책을 운영할 때는 빌드 환경의 GEAR_RELEASE_POLICY_URL에 소유자의 HTTPS 정책 URL을 지정하세요. 정책 필드는 minimum_version, latest_version, download_url, message이며 구버전 제한이 켜지면 Windows 화면에서 안내합니다. 별도의 서버 배포나 정책 게시를 수행하지 않습니다.

게임 없이 완성 EXE를 진단하려면 `"dist\에픽세븐 장비관리.exe" --self-test "C:\Temp\gear-test.json"`을 실행하세요. 결과는 지정한 파일로 저장합니다.
결과 파일 뒤에 저장된 인벤토리 화면 PNG 경로를 추가하면 각 화면의 실제 상세 판독값과 오류를 `observations`에서 확인할 수 있습니다.
