<p align="center">
  <strong>LOLManager</strong><br>
  League of Legends 클라이언트 자동 픽/밴 보조 도구
</p>

<p align="center">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-only-0078D4">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.14%2B-3776AB">
  <img alt="uv" src="https://img.shields.io/badge/uv-ready-4B32C3">
</p>

## 소개

LOLManager는 Windows LoL 클라이언트를 감지해 대전 수락, 챔피언 픽, 밴을 자동화합니다. 기본값은 한 게임만 진행하며, 메인 GUI의 `다음 게임 계속` 현재 값에 따라 게임 종료 후 다음 큐 진행 여부를 결정합니다.

LCU gameflow의 큐와 게임 모드를 식별해 랭크 게임에서는 기존 포지션별 픽/밴을 수행합니다. 칼바람에서는 전용 선호 목록을 설정하면 벤치에서 현재 챔피언보다 우선순위가 높은 챔피언을 자동으로 가져오고, 인게임·종료 감시까지 이어갑니다. 그 밖의 모드는 챔피언 선택을 자동 조작하지 않고 감시만 수행합니다.

앱을 실행하면 저장된 `다음 게임 계속` 설정과 관계없이 자동화는 `Stopped` 상태로 시작합니다. 사용자가 `Start`를 눌러야 자동화가 시작됩니다. `다음 게임 계속` 선택값은 저장되며, 자동화를 시작한 뒤 게임 종료 후 다음 큐를 진행할지 결정합니다. `Start` 후에도 체크박스를 바꿀 수 있으며, 변경값은 현재 실행의 다음 게임 종료 판단부터 실시간으로 반영됩니다. 자동 밴은 LCU 처리 지연을 고려해 밴 단계가 15초 남았을 때 실행을 시작하고 10초가 남기 전에 완료하는 것을 목표로 합니다.

OP.GG 데이터를 주기적으로 캐싱해 내가 픽하려는 챔피언 기준 추천 밴을 계산하고, 설정 GUI에서 티어, 상대 승률, score를 함께 확인할 수 있습니다. `자동 추천 (최고 score)`를 선택하면 밴 단계마다 캐시의 최고 추천 챔피언명만 입력합니다.

## 주요 기능

- LoL 클라이언트 상태 감지 및 대전 수락 자동화
- 랭크·칼바람 게임 모드 인식과 모드별 챔피언 선택 처리
- 포지션별 기본 픽, 밴, 예비 픽 최대 2개 설정
- 칼바람 선호 챔피언 우선순위 설정 및 벤치 자동 교환
- OP.GG 기반 추천 밴 정렬: 티어 점수 + 낮은 상대 승률 점수
- 경기 종료 후 OP.GG 전적 갱신 및 솔로 랭크 티어·LP와 이전 기록 대비 증감 표시
- 설정 GUI 자동 저장 및 오래된 추천 캐시 자동 갱신
- PyInstaller 기반 단일 `LOLManager.exe` 빌드

## Windows 로컬 빌드와 설치 (권장)

터미널 명령을 따로 입력할 필요 없이 Windows Explorer에서 프로젝트 루트의
`build_and_install.bat`를 더블 클릭하세요. 창은 완료 또는 실패 메시지와 함께
열린 상태로 남으며, `LOLMANAGER_NO_PAUSE=1` 환경 변수는 자동화 테스트에서만
대기 화면을 생략합니다.

이 진입점은 기존 공통 릴리스 빌더로 현재 `pyproject.toml` 버전의 portable EXE와
installer를 만든 뒤, `%LOCALAPPDATA%\Programs\LOLManager`에 사용자 권한으로
조용히 설치하고 바탕 화면/시작 메뉴 바로가기를 갱신합니다. 완료 전에는 설치된
`LOLManager.exe` 경로와 파일 버전을 다시 확인합니다.

사전 요구 사항은 `uv`와 Inno Setup 6입니다. 런처는 개발 도구를 자동 설치하지
않으며, 둘 중 하나가 없으면 `logs\build_and_install_last.log`에 해결 방법을 남기고
중단합니다. Inno Setup 6은 한 번만 설치하면 됩니다.

```bat
winget install --exact --id JRSoftware.InnoSetup
```

## 빠른 시작

요구사항:

- Windows
- Python 3.14+
- `uv`
- LoL 클라이언트

```bat
uv sync
uv run lolmanager
```

메인 GUI의 `Start`와 `Stop`은 매칭 자동화 프로세스만 제어합니다. `다음 게임
계속`은 실행 중에도 변경할 수 있고 다음 게임 종료 판단부터 반영되며 기본값은 꺼짐입니다. LoL
로비에서 대전 찾기를 수동으로 취소하면 현재 자동화 실행도 정상 종료되며 다시 큐를 시작하지 않습니다. LoL
클라이언트에 따른 창 위치, 표시/숨김, topmost, 종료 감시는 LOLManager GUI가
열려 있는 동안 계속 동작합니다. LoL 클라이언트가 앞에 있을 때 GUI가 함께
표시되며, 다른 앱으로 포커스를 옮기면 GUI가 자동으로 최소화됩니다. 사용자가
LOLManager를 직접 활성화하면 포커스가 LOLManager에 있는 동안 계속 표시되고,
다른 앱으로 전환하면 다시 최소화됩니다. 클라이언트가 다시 앞에 오면 자동으로
최소화했던 GUI만 포커스를 빼앗지 않고 복원해 클라이언트 옆에 배치합니다.
사용자가 직접 최소화한 GUI는 자동으로 복원하지 않습니다.

이미지로 감지하는 `확인`, `감사합니다`, 픽 팝업 버튼은 LoL 클라이언트가 활성
창일 때만 자동 클릭합니다. 클릭 직전에 창의 위치와 실제 클릭 지점의 소유
프로세스를 다시 확인하므로, 다른 앱으로 전환했거나 다른 창이 버튼을 가렸거나
클라이언트를 이동·최소화한 경우에는 클릭을 생략합니다. 프로세스를 확인할 수
없는 창도 클릭하지 않습니다. 팝업 자동 처리를 계속하려면 LoL 클라이언트를
앞으로 가져오고 버튼을 가린 창을 치우세요. LCU API로 처리하는 작업은 기존처럼
백그라운드에서 동작합니다.

LOLManager는 메인 창을 먼저 띄우고 백그라운드에서 OP.GG와 LoL을 준비합니다.
진행 상황은 창 하단과 Log에서 확인할 수 있습니다. 준비 중에는 중복 실행을
막기 위해 Start만 잠시 비활성화합니다. 창을 닫으면 추가 실행 시도도 중지합니다.

LoL이 열려 있지 않으면 기존 Riot Client에 연결하거나 서비스를 시작합니다.
Riot Client가 시스템 트레이에만 남아 로그인 정보를 조회할 수 없는 경우에는
런처를 한 번 열고 기존 로그인 세션이 준비될 때까지 기다립니다.
Riot의 로그인·약관 정보를 읽고 기존 동의가 확인되면 Play와 같은 로컬 API
(`POST /product-launcher/v1/products/league_of_legends/patchlines/live`)로
실행을 요청합니다. 약관 정보 로딩(464)이나 업데이트(424) 등으로 준비가
늦어지면 최대 90초 동안 상태를 다시 확인합니다. 로그인이 필요하거나 새 약관이
표시되면 Riot Client에서 직접 처리해 주세요. LOLManager가 약관에 동의하지는
않습니다. 대기 중 직접 Play를 눌러 LoL이 시작되면 추가 요청을 보내지 않습니다.

API에 연결할 수 없을 때만 `--launch-product` 실행 인자와 설정된
`LeagueClient.exe` 직접 실행을 차례로 시도합니다. 실행 요청이 접수되거나
응답이 지연되면 재요청을 멈추고 최대 30초간 LeagueClient 프로세스를
확인합니다. LOLManager가 직접 실행에 성공하면 화면에 남은
Riot Client 창에 정상 종료 메시지를 보내 창을 닫습니다(백그라운드 서비스는
유지되며 롤 클라이언트에는 영향이 없습니다). `LOLMANAGER_KEEP_RIOT_CLIENT_WINDOW=1`
로 이 동작을 끌 수 있습니다. LoL 클라이언트가 종료되면 LOLManager는 신뢰된
설치 경로에서 실행 중인 OP.GG를 자식 프로세스까지 함께 종료한 뒤 자신도
종료합니다. LOLManager가 직접 실행하지 않은 OP.GG도 함께 종료되며,
LOLManager 창을 직접 닫을 때는 OP.GG를 종료하지 않습니다.

설정 창만 열 때는 아래 명령을 사용합니다.

```bat
uv run lolmanager-config
```

CLI 도움말은 다음 명령으로 확인할 수 있습니다.

```bat
uv run lolmanager-cli --help
```

## 챔피언 선택 중 포지션 변경

챔피언 선택 중에는 LoL 클라이언트가 내게 배정한 포지션을 `Role`에 표시합니다.
자동화가 정지된 상태에서도 포지션은 확인할 수 있습니다.

`Start`로 자동화 중에 배정 포지션이 바뀌면 새 포지션의 챔피언과 예비 픽,
밴 설정을 다시 확인합니다. 이미 밴되거나 다른 플레이어가 확정한 챔피언은
후보에서 제외합니다. 밴을 마쳤다면 픽만 진행하고, 픽까지 확정했다면
포지션 표시만 바꿉니다. 새 포지션에 챔피언 설정이 없으면 수동 선택을 기다립니다.
픽 순서만 바뀐 경우에는 이전 포지션 설정을 유지합니다.

## 솔로 랭크와 LP 변화

로그인한 계정의 개인/2인 랭크를 메인 화면에서 확인할 수 있습니다.
OP.GG 조회가 실패하거나 경기 반영이 늦으면 LoL 클라이언트에서 확인한 값을
표시합니다. 줄 끝의 `OP.GG` 또는 `LoL 클라이언트`가 현재 값의 출처입니다.
두 곳 모두 조회할 수 없으면 저장한 값에 `마지막 기록`을 표시하고 재시도합니다.

- 같은 단계에서 LP가 오르면 `플래티넘 1 · 42 LP (이전 6 LP, +36 LP)`처럼 표시합니다.
- 오른 LP는 초록색과 `+`, 떨어진 LP는 빨간색과 `-`로 표시합니다. 변화가 없으면 기본 글자색을 유지합니다.
- 승급·강등 시에는 `골드 1 95 → 플래티넘 4 16 LP (+21 LP)`처럼 두 단계를 함께 표시합니다.
  한 단계는 100 LP로 계산하고 마스터 이상은 LP를 그대로 비교합니다.
- 증감은 **직전의 서로 다른 두 기록**을 비교한 값으로, 여러 경기의 결과를 포함할 수 있습니다.
  같은 값을 다시 조회하거나 앱을 재시작해도 비교 결과가 유지됩니다.
- 처음에는 OP.GG 갱신 전 기록이 있으면 비교에 사용합니다. 비교할 기록이 없거나
  언랭크 상태라면 증감을 표시하지 않습니다.

최근 두 기록은 서버와 계정별로 구분해 `%APPDATA%\LOLManager\solo_rank_history.json`에
저장합니다. 계정 구분에는 서버와 PUUID의 해시를 쓰며 닉네임은 저장하지 않습니다.

## 개발 검증

테스트는 프로젝트 dev 의존성을 포함해 실행합니다.

```bat
uv lock --check
uv run --group dev python -m pytest -q
```

`main`, `develop`, hotfix/release 브랜치의 push와 PR에서 Windows CI가 lockfile과
전체 테스트를 검증합니다. 릴리스에서도 의존성 설치, 테스트, 패키지 빌드를 각각
독립된 단계로 실행하므로 앞 단계가 실패하면 게시 단계로 진행하지 않습니다.
게시 전에 실제 Windows EXE의 도움말을 실행해 시작 여부와 한글 출력 인코딩도
검증합니다. 이 검증은 게임 클라이언트를 실행하거나 조작하지 않습니다.

자동화 코드는 매칭 제어(`cli/matchmaking.py`), 픽 후보 가용성
(`cli/champion_selection.py`), 게임 종료와 다음 게임 정책(`cli/postgame.py`)으로
분리되어 있습니다. 실행 상태와 클릭 대기 정보는 `RuntimeState`에서 함께
관리합니다. CLI와 GUI는 버전이 있는 구조화된 이벤트를 전달하며, 로그 문구를
바꾸어도 화면 상태 갱신에 영향을 주지 않습니다. 추천 캐시의 읽기·수정·저장은
파일 잠금으로 보호해 메인 창과 설정 창의 동시 갱신 결과를 보존합니다.

## 설정

설정 GUI에서 포지션별로 아래 값을 고릅니다. 변경 내용은 사용자 액션마다 자동 저장됩니다.

| 항목 | 설명 |
| --- | --- |
| `champion` | 기본으로 픽할 챔피언 |
| `ban` | 직접 지정 밴 또는 `자동 추천 (최고 score)` |
| `pick_coord` | 챔피언 선택 좌표. 비우면 기본값 사용 |
| `reserve_picks` | 기본 픽이 막혔을 때 사용할 예비 픽 최대 2개 |

칼바람 자동 선택은 설정 창의 **칼바람** 탭에서 켭니다. 선호 챔피언을 추가하고
**위로 / 아래로** 버튼으로 우선순위를 정하세요. **티어순 정렬**은 직접 옮긴 챔피언의
위치를 유지하며 나머지 챔피언을 OP.GG 순위로 정렬합니다. 변경은 자동 저장되며 메인 앱에서
**Stop → Start**하면 적용됩니다. 기본값은 꺼짐이며 선호 목록도 비어 있습니다.
칼바람 자동 선택을 켜고 선호 목록을 설정했다면 포지션별 챔피언을 지정하지
않아도 메인 창에서 시작할 수 있습니다.

선호 목록과 추가 후보에는 OP.GG **칼바람 전용 티어**가 표시됩니다.
등록한 챔피언을 삭제하면 추가 후보에 다시 나타납니다.
티어 데이터는 하루 동안 캐시하며, 갱신 실패 시 저장된 자료를 사용하고 상태를 표시합니다.
저장된 티어 자료도 없으면 추가 후보를 이름순으로 표시합니다.

챔피언 선택 초기에 제시된 카드 중 **선호 목록에서 가장 앞선 챔피언**을 자동으로 선택합니다.
선호 챔피언이 제시되지 않았다면 첫 번째 카드를 선택해 미선택으로 남지 않게 합니다.
이후에는 벤치를 주기적으로 확인해 현재 챔피언보다 더 선호하는, 사용 가능한 챔피언만
교환합니다. 챔피언을 직접 변경하면 해당 픽창의 자동 선택을 멈춥니다.
클라이언트 연결이나 선택 요청이 실패하면 상태를 다시 확인하며, 선택 또는 교환 결과가
확인된 경우에만 완료 로그를 표시합니다.

설정 파일에는 포지션 설정과 별도로 다음 항목을 저장합니다. 목록의 앞쪽이 높은 우선순위입니다.

```json
{
  "aram": {
    "enabled": true,
    "preferred_champions": ["아리", "럭스", "애쉬"]
  }
}
```

설정 파일:

```text
%APPDATA%\LOLManager\champion_config.json
```

OP.GG 추천 캐시:

```text
%APPDATA%\LOLManager\opgg_counter_recommendation_cache.json
```

환경 변수:

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `LOLMANAGER_CHAMPSELECT_ACTION_CONFIRM_TIMEOUT_SEC` | `2.0` | LCU 픽/밴 선택 및 완료 확인 대기 시간(초) |
| `LOLMANAGER_LEAGUE_CLIENT_EXE` | `C:\Riot Games\League of Legends\LeagueClient.exe` | LeagueClient 실행 파일 경로 |
| `LOLMANAGER_RIOT_CLIENT_SERVICES_EXE` | 자동 탐지 | RiotClientServices 실행 파일 경로. 기본 경로와 League 설치 위치 인접 경로를 먼저 찾습니다. |
| `LOLMANAGER_OPGG_EXE` | 자동 탐지 | OP.GG 실행 파일 경로. `%LOCALAPPDATA%\Programs\OP.GG\OP.GG.exe` 등을 먼저 찾습니다. |
| `LOLMANAGER_ALLOW_UNTRUSTED_APP_PATHS` | 비활성 | `LOLMANAGER_OPGG_EXE`가 표준 설치 위치 밖의 `OP.GG.exe`를 가리킬 때 `1`로 명시 허용 |
| `LOLMANAGER_KEEP_RIOT_CLIENT_WINDOW` | 비활성 | 롤 클라이언트 직접 실행 후 Riot Client 창 자동 종료를 끄려면 `1` |

## EXE 빌드

개발용 portable EXE와 프로젝트 루트 바로가기만 갱신하려면 아래 고급 명령을
사용합니다. 일반적인 로컬 설치에는 위의 `build_and_install.bat`를 사용하세요.

```bat
scripts\build_exe.bat
```

빌드 결과:

- `LOLManager.exe`
- `logs\build_exe_last.log`

빌드가 끝나면 바탕화면과 시작 메뉴 바로가기를 갱신합니다.

## 릴리스 빌드

portable EXE, per-user installer, SHA-256 목록을 한 번에 생성합니다. installer 빌드에는 Inno Setup 6이 필요합니다.

`vX.Y.Z` 형식의 새 hotfix/release 태그가 GitHub에 push되면 Windows GitHub Actions가
태그와 패키지 버전을 검증하고, 전체 테스트·패키지 빌드·installer 빌드를 통과한
뒤 portable EXE, installer, `SHA256SUMS.txt`를 해당 GitHub Release에 생성합니다.
같은 태그의 공개 자산은 재실행으로 교체하지 않으며, 기존 태그를 소급 배포하지도
않습니다.

GitHub Releases에는 최신 정식 버전 하나만 유지합니다. 새 릴리스의 portable EXE,
installer, 체크섬 업로드가 완료된 뒤 이전 릴리스와 첨부 파일을 자동으로 삭제합니다.
Git 태그와 커밋 이력은 유지하며, 게시 실패 시에는 이전 릴리스를 보존합니다.
과거 태그의 작업을 다시 실행해도 버전 번호가 가장 높은 정식 릴리스를 유지합니다.

```bat
winget install --exact --id JRSoftware.InnoSetup
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

`dist\release` 결과:

- `LOLManager-vX.Y.Z.exe`
- `LOLManager-Setup-vX.Y.Z.exe`
- `SHA256SUMS.txt`

installer는 `%LOCALAPPDATA%\Programs\LOLManager`에 사용자 권한으로 설치합니다. 시작 메뉴 바로가기는 항상 만들고, 바탕 화면 바로가기는 기본 선택 항목입니다. 업그레이드와 제거 과정에서 `%APPDATA%\LOLManager`의 설정과 캐시는 삭제하지 않습니다.

릴리스 바이너리는 코드 서명되지 않았으므로 Windows SmartScreen 경고가 표시될 수 있습니다. 다운로드한 파일은 함께 제공되는 `SHA256SUMS.txt`로 검증하세요.

## 설치형 자동 업데이트

Inno Setup의 HKCU AppId 설치 기록에서 `InstallLocation`을 읽어, 그 경로의 frozen `LOLManager.exe`와 내장 `FileVersion`이 현재 `X.Y.Z.0`과 정확히 일치할 때만 시작 뒤 백그라운드에서 stable GitHub Release를 확인합니다. `uv run` 등의 소스 실행과 portable EXE는 업데이트 확인·다운로드 대상이 아닙니다.

- 업데이트는 정확히 `LOLManager-Setup-vX.Y.Z.exe`와 같은 Release의 `SHA256SUMS.txt`만 사용합니다. 승인된 GitHub HTTPS host에서만 받아 최대 300 MiB까지 스트리밍 다운로드 후 SHA-256으로 검증하고, GitHub가 asset digest를 제공하면 그 값도 함께 확인합니다.
- 사용자 확인 뒤 installer는 `%LOCALAPPDATA%\LOLManager\updates\vX.Y.Z`에 원자적으로 스테이징됩니다. `pending-update.json`(schema 1)은 `ready` 또는 `launched` 상태, 대상 tag/version, installer SHA-256, installer 로그 경로를 보존합니다. 다음 시작은 `launched` 대상과 실제 내장 `FileVersion`을 비교해 성공 시에만 정리하고, 불일치 시 재시도 가능한 실패로 알립니다.
- 게임, 자동화 또는 다른 LOLManager GUI 인스턴스가 실행 중이면 업데이트는 유휴 상태나 앱 종료까지 보류됩니다. `Stop`은 기존처럼 자동화 CLI만 종료하며, GUI의 정상 종료 경로가 installer 시작을 소유합니다.
- 적용 시 별도 updater 프로그램이나 PowerShell helper를 만들지 않습니다. 종료 중인 `LOLManager.exe`가 `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=… /LOLMANAGER_RELAUNCH=1 /LOG=…` 계약으로 silent installer를 직접 시작합니다. one-file build에서는 동일한 설치 EXE인 PyInstaller bootstrap 부모 PID까지 기다린 뒤, installer가 알 수 없는 잔여 GUI·자동화·인게임 프로세스를 종료하지 않고 안전하게 중단합니다. 성공한 명시적 재시작에만 새 `LOLManager.exe`를 실행하며, 시작 실패는 native Windows 오류 대화상자를 표시하고 상태와 installer 로그를 보존하여 다음 시작에서 재시도할 수 있습니다.

## 바로가기

```bat
scripts\install_shortcuts.bat
scripts\uninstall_shortcuts.bat
```

`install_shortcuts.bat`는 프로젝트 루트의 `LOLManager.exe`가 필요합니다.

## 문제 해결

OP.GG fallback 브라우저가 필요하다는 오류가 나면 Chromium을 설치합니다.

```bat
uv run python -m playwright install chromium
```

`tkinter` import 오류가 나면 Tk 지원이 포함된 Python 배포판을 사용해야 합니다.

이미지 템플릿 오류가 나면 아래 리소스 폴더가 포함되어 있는지 확인합니다.

```text
src\lolmanager\resources\images\1280
```
