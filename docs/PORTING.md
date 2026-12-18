# 아마가미 조금 오마케극장 iOS 네이티브 포팅 검토

상태: 로컬 분석과 터치 입력/메뉴 명세(`INPUT_MENU_SPEC.md`), 게임 폴더 검증 도구(`tools/validate_game_folder.py`, 보관본 전 항목 통과), 스크립트 오버레이 생성 도구(`tools/make_overlay.py`, 패치 4곳 전부 정확히 1회 매칭 확인)까지 완료 (2026-12-18). GitHub 저장소는 사용자가 직접 생성하고 올린 뒤 봐달라고 할 때만 확인하기로 해서 외부 엔진 소스는 아직 받지 않았다. 다음 단계는 사용자가 저장소를 올리고 확인을 요청하면, 그때 krkrsdl2 + wuvorbis 소스를 보고 iOS 빌드 게이트부터 실증하는 것이다.

## 게임 구조 (실측)

- 엔진: 吉里吉里2 (Kirikiri2) 실행 코어 2.30.2.416 / TJS2 2.4.27, KAG 3.26
- 해상도: 800x600 (`system/Config.tjs`의 scWidth/scHeight), 배경 JPG도 800x600
- `amagami_TG.exe` (70MB) 안에 XP3가 내장돼 있다 (4,209개 엔트리, 보호 플래그). 하지만 같은 내용이 비보호 상태로 풀린 `data.xp3` (4,208개 엔트리)가 따로 있어, iOS에서는 exe 내장본이 아니라 `data.xp3`를 쓰면 된다.
- `data.xp3` 내용: TLG6 이미지 3,790개, JPG 334개, PNG 30개, TJS 26개, KS 시나리오 23개. 스크립트는 UTF-16LE 평문이다.
- 외부 아카이브: `bgm.xp3`, `se.xp3`, `sys_sound.xp3`, `sys_voice.xp3`, 빈 `voice.xp3`, 그리고 `EX1`~`EX6` 폴더의 bgimage/fgimage/image/scenario/sys_graphic/voice xp3. `system/Initialize.tjs`가 `useArchiveIfExists`로 이 목록을 전부 자동 경로에 등록한다.
- 보호 플래그(0x80000000)가 붙은 아카이브도 데이터 자체는 평문이다 (OGG/TLG 헤더 그대로 읽힘). 별도 XP3 암호화/필터는 없다.
- 플러그인: 스크립트가 거는 건 `wuvorbis.dll` (Ogg Vorbis) 하나뿐이다. 네이티브 엔진 내장 Vorbis로 대체하면 된다.
- `amagamiEx.dll`은 게임 플러그인이 아니라 한글 패치용 폰트 후킹 DLL이다 (MinHook + CreateFontIndirectA 후킹 + 커스텀 폰트 로드). iOS에서는 DLL을 버리고 `font.ttf` (Pyeojin Gothic SemiBold)를 등록한 뒤, 오버레이 Config(`tools/make_overlay.py`가 임포트 시 생성)에서 폰트 페이스를 "Pyeojin Gothic"으로 바꿔 연결하면 같은 결과가 된다.
- 세이브: `saveDataLocation = "amgm_TG_save"`, 실제 폴더는 `amgm_tg_save` (대소문자 다름). iOS 파일 시스템은 대소문자를 구분하므로 매핑이 필요하다.

## 판정

x86 에뮬레이션이 아니라 Kirikiri 엔진을 ARM64 네이티브로 재호스팅하는 게 정답이다. TJS2 스크립트와 XP3/TLG/OGG 자산을 그대로 읽는 엔진이 이미 여럿 있어, JIT도 Win32 HLE도 필요 없다. 악튜러스 때보다 훨씬 가볍다.

## 데이터 배치안

- 앱에는 게임 데이터를 넣지 않는다. 악튜러스 때처럼 폴더 전용 피커로 게임 폴더를 고르게 하고, 보안 범위 북마크를 저장해 재실행 때 자동 시작한다.
- 읽을 것: `data.xp3`, `bgm.xp3`, `se.xp3`, `sys_sound.xp3`, `sys_voice.xp3`, `voice.xp3`, `EX1`~`EX6/*.xp3`, `font.ttf`
- 안 읽을 것: `amagami_TG.exe`, `amagamiEx.dll`, `epuninst.exe`, `.cf` 설정 파일
- 세이브는 앱 샌드박스 안 쓰기 가능 경로에 두고, 기존 `amgm_tg_save`를 가져올 수 있게 한다.

## 패치 포인트

1. `startup.tjs` 첫머리의 재실행 분기: `-debugwin=no` 인자가 없으면 자기 자신을 다시 실행하고 종료한다. iOS에서는 인자를 주입하거나, 오버레이 패치 스크립트로 이 분기를 우회해야 한다.
2. 폰트: MS PGothic -> Pyeojin Gothic SemiBold 매핑, `font.ttf` 등록.
3. `wuvorbis.dll` loadplugin: 엔진 내장 Vorbis로 연결하거나 무시 처리.
4. 입력 (터치 전용 설계):
   - 탭: 대사 진행 (좌클릭). 메인 메뉴 버튼의 호버 음성/안내는 터치 다운에서 재생하고 탭으로 확정한다.
   - 두 손가락 탭: 메뉴 호출. 메뉴 버튼이나 상단 메뉴바는 상시 표시하지 않고, 길게 누르기도 메뉴 호출에 쓰지 않는다 (오작동 방지).
   - 두 손가락 탭으로 여는 네이티브 오버레이 시트 하나에 두 메뉴를 통합한다. 위쪽 섹션은 게임 자체 우클릭 메뉴 항목(`scenario/rclick.ks`: 창 숨기기 / 메시지 이력 / 메인 메뉴로 / 종료), 아래쪽 섹션은 윈도우 메뉴바 항목(시스템 / 문자 표시 / 북마크 불러오기 / 북마크 저장 / 화면 / 도움말)이다. 선택하면 해당 스크립트 동작이나 KAG MenuItem 클릭 핸들러를 호출한다. 메뉴 트리는 `system/Menus.tjs`가 만드는 caption/checked/enabled/children 구조를 그대로 읽어 그린다. 북마크는 50슬롯 + 날짜 표시라 스크롤 목록이 네이티브 시트에 맞는다.
   - 시트 바깥을 탭하거나 두 손가락 탭을 다시 하면 닫힌다.
   - 위로 스와이프: 메시지 이력(백로그), 아래로 스와이프: 닫기. 마우스 휠과 같은 동작.
   - 화면 메뉴의 창 모드/전체 화면은 레터박스/꽉 채우기 전환으로 대체한다. 도움말의 정보 표시는 앱 정보 시트로 대체한다.
   - iPad 키보드 단축키는 그대로 유지한다.
   - 입력 아이디 전수 대조는 악튜러스 때 규칙대로, 매핑 없는 입력이 조용히 버려지지 않게 센다.
5. 화면: 800x600 (4:3) 레터박스, iPhone/iPad 양쪽. 확대 시 필터 선택.
6. 세이브 경로 대소문자와 쓰기 권한 매핑.

## 엔진 후보 (웹 조사, 소스 미수신)

- Kirikiroid2 (zeas2): Kirikiri2/Z의 크로스플랫폼 포트로 iOS IPA가 존재하고 상용 게임 호환성이 가장 좋다. 다만 upstream 저장소에서 iOS Xcode 프로젝트가 제거돼 빌드 방법이 불완전하다는 이슈가 있다. https://github.com/zeas2/Kirikiroid2 , https://github.com/zeas2/Kirikiroid2/issues/89
- krkrsdl2: Kirikiri Z의 SDL2 포트로 CMake 빌드가 깔끔하지만, 공식 문서가 "상용 게임 무수정 실행은 미지원"이라고 명시한다. https://krkrsdl2.github.io/krkrsdl2/en/
- krkr2 (2468785842): SDL3 기반 현대적 포크지만 iOS 빌드가 일시 비활성 상태다. https://github.com/2468785842/krkr2
- Wamsoft krkrz_dev: SDL3 크로스플랫폼이지만 대상에 iOS가 없다.

추천 순서: 이 게임은 평문 XP3 + wuvorbis 하나뿐인 바닐라 KAG3 구조라 Kirikiroid2의 상용 게임 호환성 땜빵이 필요 없다. 그래서 krkrsdl2 직행을 1순위로 시도하고, 아래 검증 게이트에서 막히면 Kirikiroid2 계열 포크로 폴백한다. 어느 쪽이든 폴더 피커 + 북마크 자동 시작 셸은 악튜러스 방식을 재사용한다.

단, "krkrsdl2 공식 iOS 타깃으로 바로 된다"는 말은 과장이 섞여 있다:

- iOS 빌드 경로(CMake로 Xcode 프로젝트 생성)와 iOS용 코드 분기는 있지만, 공식 자동 빌드 목록에 iOS는 없다. 최신 Xcode에서 실제로 컴파일되는지는 GitHub 허용 후 첫 빌드로 확인해야 한다.
- wuvorbis는 코어 내장이 아니라 별도 플러그인 저장소로 배포된다 (데스크톱은 `wuvorbis.so`). iOS에서는 동적 로딩이 안 되므로 정적 통합과 loadplugin 매핑이 우리 몫이다.
- 공식 문서는 수정된 KAG3와의 사용을 전제하고 상용 게임 무수정 실행은 미지원이라고 명시한다. 우리 KAG 3.26 스크립트가 Kirikiri Z 베이스에서 어디까지 도는지가 최대 변수다.
- FreeType 렌더러는 있지만, MS PGothic이라는 폰트 이름 요청을 `font.ttf`로 연결하는 등록/매핑은 여전히 필요하다.

검증 게이트 (GitHub 허용 후 순서대로):

1. krkrsdl2 iOS 타깃이 GitHub Actions 최신 Xcode에서 컴파일되는가
2. wuvorbis 정적 통합 후 OGG BGM/음성이 재생되는가
3. 무수정 KAG 3.26 스크립트로 기동 -> 타이틀 -> 본편 진입, 메뉴, 세이브/로드, EX 선택이 되는가
4. 폰트 등록 + 오버레이 Config 페이스 교체 후 한글 대사가 깨지지 않는가

## 빌드 루프 (악튜러스 규칙 재사용)

- 맥 없이 GitHub Actions로 서명 없는 IPA 빌드, 사이드로딩.
- 업로드는 한 커밋으로, 이전 워크플로 실행은 현재 빌드 성공 뒤에만 삭제해 최근 성공만 남긴다.
- 성공 시 IPA를 zip으로 압축해 채팅으로 직접 전달한다.
- 게임 데이터는 저장소에 절대 올리지 않는다. 엔진 소스 라이선스 표기는 저장소에 남긴다.

## 결정 필요 (나중에)

- 엔진 후보 확정 (GitHub 허용 후 소스 확인이 먼저)
- 새 저장소 이름과 공개 여부
- 앱 아이콘

## 분석 도구

- `tools/xp3_list.py`: XP3 엔트리 목록 출력. exe 내장 XP3는 베이스 오프셋(3463168)을 인자로 준다.
