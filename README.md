# Family Diary

**한국어** · [English](#english)

가정용 서버에 직접 설치해 쓰는 가족 일기장입니다.
매일 일기를 쓰고, **Immich** 또는 **구글 드라이브** 폴더의 사진·동영상을 붙이고,
**구글 캘린더** 일정으로 제목과 라벨을 채우며, 일기장마다 원하는 가족 그룹에만 공개할 수 있습니다.

화면은 한국어가 기본이며, 계정마다 일부 언어 지원됩니다.

<img width="636" height="411" alt="image" src="https://github.com/user-attachments/assets/5805be8b-137c-4cb6-a367-f4310dcc2f3d" />

## 기능

- **타임라인 · 달력 · 사진 보기** — 느린 모바일 회선에서도 빠름 (gzip, ETag/304, 최근 일기 40편 먼저 표시)
- **일기장 여러 개** — 일기장마다 주인, 라벨, 머리글, D+ 날짜, 캘린더, 사진 출처를 따로 설정
- **그룹과 공개 범위** — 가족 그룹을 일기장에 *보기* 또는 *함께 쓰기*로 연결. 일기마다 일기장 기본값 / 그룹 선택 / *나만* 중 선택
- **일기장별 사진 권한** — 관리자가 한도(사진 검색, 정확한 위치, 인물)를 정하고 일기장 주인은 그 안에서 좁히기만 가능.
  위치는 정확히(약 10 m) · 보통(약 100 m) · 대략(약 1 km) · 숨김 중 선택
- **Immich 연동** — 사진 고르기, 인물·장소·스마트 검색, 비슷한 사진, 동영상 재생(구간 스트리밍),
  태그 동기화(선택), Immich 사진 번호가 바뀌어도 파일 지문으로 자동 재연결. 일기장마다 별도 Immich 서버 사용 가능
- **구글 드라이브 폴더**를 사진 출처로 사용 (서비스 계정, 읽기 전용). 나중에 같은 파일을 Immich 로 옮기면 파일 지문으로 찾아 Immich 사진으로 바꾸기 (관리 → 일기장)
- **구글 캘린더** — 제목이 일기장 라벨로 시작하는(또는 포함하는) 일정으로 일기 제목·라벨 채우기
- **자동 일기** — 사진과 일정으로 한 달치 일기를 만들거나 채우기
- **Chip** — 일기장마다 정하는 수치 기록 (키, 몸무게, LDL 콜레스테롤 등)
- **가져오기** — 베이비타임 내보내기·키즈노트 백업을 구글 드라이브 일기장 폴더에 올려서 (내 일기장 → 육아 앱 일기 가져오기),
  NAS 에 풀어 둔 키즈노트 백업은 이미 Immich 에 있는 사진과 연결 (관리 → 도구)
- **관리 화면** — 계정, 그룹, 일기장, 연결, 도구, 변경 기록

## 보안

- 비밀번호는 argon2 로 저장, 서버 측 세션 (쿠키에는 무작위 번호만, DB 에는 그 해시만)
- CSRF 방지, 사용자·접속 주소별 로그인 시도 제한, 보안 헤더 (CSP, 프레임 차단, HTTPS 에서 HSTS)
- 관리자 계정은 일기를 보지 않으며, 5분 동안 사용하지 않으면 자동 로그아웃
- 썸네일과 목록은 기기에 저장되지만 볼 때마다 서버에 다시 확인하므로 권한 변경이 바로 반영됨.
  로그아웃하면 기기 저장본을 지움 (`Clear-Site-Data`)
- **키 잠금**: `FD_DATA_KEY` 를 설정하면 Immich API 키와 구글 키 파일을 잠근 상태로 저장.
  DB 나 `data/` 백업이 유출되어도 키를 쓸 수 없음
- `IMMICH_ALLOWED=public` 은 사설·내부망 주소를 막아 내부망 엿보기를 방지

## 필요한 것

- Docker (Compose)
- 앞단에 HTTPS 리버스 프록시 (Synology 리버스 프록시, nginx, Traefik, Caddy 등)
- 선택: Immich, 구글 클라우드 서비스 계정 (Calendar / Drive API)

## 빠른 시작

```sh
git clone https://github.com/reheinz/family-diary.git
cd family-diary
cp docker-compose.example.yml docker-compose.yml
cp .env.example .env
openssl rand -base64 48          # 결과를 .env 의 FD_DATA_KEY 에 붙여 넣기
# .env 편집: APP_VOLUME = 이 폴더의 절대 경로, KIDSNOTE, TRUSTED_PROXIES, APP_TIMEZONE
docker compose up -d
```

리버스 프록시(HTTPS)를 `127.0.0.1:18080` 으로 연결한 뒤 사이트를 엽니다.

**첫 로그인:** `admin` / `admin`. 다른 기능을 쓰기 전에 아이디와 비밀번호를 반드시 바꿔야 합니다.
관리자 계정은 계정·그룹·일기장 관리만 하므로, 일기를 쓸 일반 계정을 따로 만드세요.

## 설정 (환경 변수)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `FD_DATA_KEY` | *(비어 있음)* | 32자 이상 무작위 문자열. API 키·구글 키를 잠가서 저장. 따로 보관하고, 잃어버리면 관리 화면에서 키를 다시 입력 |
| `TRUSTED_PROXIES` | *(비어 있음)* | `X-Forwarded-For` 를 믿을 리버스 프록시 IP/대역. 프록시 뒤에서는 설정해야 로그인 시도 제한이 접속자별로 정확히 동작 |
| `IMMICH_ALLOWED` | `off` | `off` · `public`(인터넷 https 주소만) · `true`(모든 주소, 예: 집 안 `http://`) |
| `SESSION_HTTPS_ONLY` | `false` | HTTPS 로 운영하면 `true` (보안 쿠키, HSTS) |
| `APP_TIMEZONE` | `Asia/Seoul` | 사진·일정 날짜에 쓰는 시간대 (IANA 이름) |
| `DATABASE_URL` | `sqlite:///./data/family_diary.db` | SQLite DB 위치 |
| `SESSION_SECRET` | *(자동)* | 쿠키 서명 비밀값. 비워 두면 `data/.session_secret` 에 자동 생성 |
| `KIDSNOTE_DIR` | `/import/kidsnote` | 키즈노트 백업을 연결한 위치 (읽기 전용) |
| `DIARY_MAX_VIDEO_SECONDS` | `120` | 붙일 수 있는 Immich 동영상의 최대 길이(초) |
| `GDRIVE_MAX_VIDEO_SECONDS` | `10` | 구글 드라이브 동영상 최대 길이(초, 원본을 그대로 전송) |
| `GOOGLE_CACHE_SECONDS` | `21600` | 구글 캘린더 캐시(초) |
| `GDRIVE_SYNC_SECONDS` | `21600` | 구글 드라이브 폴더 목록 새로 받는 주기(초) |
| `GOOGLE_SA_FILE` | `/app/data/google_sa.json` | 서비스 계정 키 위치 (관리 화면에서 올림) |

`TRUSTED_PROXIES` 확인: 관리자로 로그인한 뒤 `/api/admin/client-ip` 를 열어 `client_ip` 가 프록시가 아닌 내 폰·PC 주소로 나오면 정상입니다.

## 서비스 연결

- **Immich** — 관리 → 연결. Immich 에서 이 앱 전용 API 키를 만들어 넣고, *연결 시험* 으로 권한을 확인합니다.
  일기장 전용 Immich 는 관리 → 일기장에서 설정합니다.

Immich API 키 권한

| 권한 | 쓰는 곳 | 필요 |
|---|---|---|
| `asset.read` | 사진 검색(날짜·장소·스마트), 사진 정보, 파일 지문 확인, 검색어 추천 | **필수** |
| `asset.view` | 썸네일·미리보기, 동영상 재생 | **필수** |
| `person.read` | 인물 검색, 기본 인물, 얼굴 사진 | 인물 기능을 쓸 때 |
| `tag.read`, `tag.create`, `tag.asset` | 일기 태그를 Immich 태그로 동기화 | 일기장에서 태그 동기화를 켤 때 |
| `user.read`, `server.about` | 연결 시험에서 사용자 이름·버전 표시 | 선택 |


- **구글** — 구글 클라우드에서 서비스 계정을 만들고 *Google Calendar API* 와 *Google Drive API* 를 켠 뒤,
  JSON 키를 관리 → 연결에 올립니다. 캘린더·드라이브 폴더를 서비스 계정 이메일에 공유하고 관리 → 일기장에서 연결합니다.



## 육아 앱 기록 가져오기

### 구글 드라이브 일기장: 베이비타임 · 키즈노트

일기장에 연결된 구글 드라이브 폴더 안에 아래처럼 올린 뒤, **내 일기장 → 육아 앱 일기 가져오기**에서 앱을 고르고 *미리 보기* → *가져오기* 를 누릅니다.
중간 폴더(어린이집·아이 이름 등)는 몇 겹이든 괜찮습니다.

```text
(일기장에 연결된 드라이브 폴더)/
├─ BabyTime/
│  ├─ diary_2021_desc.txt          ← 베이비타임에서 내보낸 일기 (이름에 desc 가 들어간 TXT)
│  └─ images/
│     ├─ 20210625_101112.jpg       ← TXT 에 적힌 사진 파일 (TXT 와 같은 폴더나 그 아래)
│     └─ …
└─ Kidsnote/
   └─ 어린이집/                     ← 직접 만든 폴더 (자유)
      ├─ Kidsnote_album/
      │  └─ 2021-06-25-생일파티-511008951/    ← 게시글 하나 = 그날 일기 한 편
      │     ├─ text.txt
      │     ├─ photos/  001.jpg  002.jpg …
      │     └─ videos/  001.mp4 …
      └─ Kidsnote_report/
         └─ 2021-06-26-알림장-511008952/
            ├─ text.txt
            └─ photos/  001.jpg
```

- 키즈노트 게시글 폴더는 이름이 `YYYY-MM-DD-제목-번호` 형태여야 합니다. 직접 만든 폴더 이름은 날짜로 시작하지 않게 하세요.
- 구글 드라이브 동영상은 원본을 그대로 보내므로 `GDRIVE_MAX_VIDEO_SECONDS`(기본 10초)보다 긴 동영상은 붙지 않습니다.
- 이미 가져온 게시글·날짜는 다시 가져와도 겹치지 않습니다.

### Immich 일기장: NAS 에 둔 키즈노트 백업

이미 Immich 에 올라가 있는 사진과 연결해 일기를 만듭니다 (**관리 → 도구 → [키즈노트] 백업 가져오기**).

1. 키즈노트 백업을 NAS 에 풀고, compose 의 `${KIDSNOTE}` 로 컨테이너의 `/import/kidsnote` 에 **읽기 전용**으로 연결합니다 (폴더 구조는 위 `Kidsnote/` 와 같음).
2. 가져오는 동안만 Immich API 키에 권한을 **임시로** 추가합니다.

   | 권한 | 필요할 때 |
   |---|---|
   | `asset.download` | 원본을 비교해 같은 사진 찾기 |
   | `asset.upload`, `asset.update` | Immich 에 없는 파일을 올리고 설명·날짜·위치 넣기 |
   | `album.read`, `albumAsset.create` | 앨범을 골라 넣을 때 |

3. 끝나면 추가한 권한을 다시 빼거나, 가져오기용으로 만든 키를 지웁니다.

## 데이터와 백업

실행 중에 바뀌는 것은 모두 `data/` 에 있습니다.

| 파일 | 내용 |
|---|---|
| `family_diary.db` (+ `-wal`, `-shm`) | 모든 일기·계정·설정 (`FD_DATA_KEY` 가 있으면 API 키는 잠긴 상태) |
| `family_diary.db.bak_*` | 자동 일기 실행 전 자동 백업 (최근 3개 유지) |
| `.session_secret` | 쿠키 서명 비밀값 (잃어버리면 모두 한 번 다시 로그인할 뿐) |
| `google_sa.json` | 구글 서비스 계정 키 (`FD_DATA_KEY` 가 있으면 잠긴 상태) |

`data/` 는 가능하면 클라이언트 측 암호화로 정기 백업하고, `FD_DATA_KEY` 는 백업과 다른 곳에 보관하세요.

## 도구

```sh
# 사용자가 일기장마다 사진 검색·위치·인물을 왜 보는지(또는 못 보는지) 설명 (읽기 전용)
docker exec -it family-diary /opt/venv/bin/python -m app.perm_check <아이디> [사진번호]
```

## 라이선스

[GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
이 코드를 고쳐서 배포하거나 **네트워크 서비스로 제공**하는 경우, 고친 소스 코드를 같은 라이선스로 공개해야 합니다.

---

## English

[한국어](#family-diary) · **English**

A self-hosted family diary for a home server.
Write daily entries, attach photos and videos from **Immich** or a **Google Drive** folder,
pull titles and labels from **Google Calendar**, and share each diary with exactly the family groups you choose.

The UI is Korean by default, available other language per account.

### Features

- **Timeline, calendar and photo views** — fast on slow mobile networks (gzip, ETag/304, the latest 40 entries load first).
- **Several diaries** — each with its own owner, labels, header, D+ counter, calendars and photo source.
- **Groups and audience** — link family groups to a diary as *view* or *co-write*; each entry can follow the diary default, pick groups, or be *only me*.
- **Per-diary photo permissions** — the admin sets limits (photo search, exact location, people); the diary owner can only narrow them.
  Location can be shown exact (~10 m), mid (~100 m), coarse (~1 km) or hidden.
- **Immich integration** — photo picker, people / place / smart search, similar photos, video playback (range streaming),
  optional tag sync, and automatic relinking by file fingerprint when Immich IDs change.
  A diary can also use its own Immich server.
- **Google Drive folder** as a photo source (read-only, via a service account). If the same files are later moved to Immich, Drive photos can be replaced with them by file fingerprint (Admin → Diaries).
- **Google Calendar** — fill entry titles and labels from events whose titles start with (or contain) a diary label.
- **Auto diary** — create or fill a month of entries from photos and calendar events.
- **Chips** — numeric records defined per diary (height, weight, LDL cholesterol, …).
- **Imports** — BabyTime exports and Kidsnote backups uploaded to a Google Drive diary's folder (My diaries → Import from parenting app);
  Kidsnote backups extracted on the NAS are linked to photos already in Immich (Admin → Tools).
- **Admin console** — accounts, groups, diaries, connections, tools, and a change log.

### Security

- Passwords hashed with argon2; server-side sessions (the cookie holds only a random ID, the DB only its hash).
- CSRF protection, login rate limiting per user/address, strict security headers (CSP, frame deny, HSTS on HTTPS).
- Admin accounts never read entries; they log out after 5 minutes of inactivity.
- Thumbnails and lists are cached on the device but revalidated on every view, so permission changes apply immediately.
  Logging out clears the device cache (`Clear-Site-Data`).
- **Key sealing**: with `FD_DATA_KEY` set, Immich API keys and the Google key file are stored sealed,
  so a leaked database or `data/` backup does not expose them.
- `IMMICH_ALLOWED=public` blocks private/LAN addresses to prevent internal network probing.

### Requirements

- Docker (Compose)
- A reverse proxy with HTTPS in front of the app (Synology reverse proxy, nginx, Traefik, Caddy, …)
- Optional: Immich, a Google Cloud service account (Calendar / Drive API)

### Quick start

```sh
git clone https://github.com/reheinz/family-diary.git
cd family-diary
cp docker-compose.example.yml docker-compose.yml
cp .env.example .env
openssl rand -base64 48          # paste the result into FD_DATA_KEY in .env
# edit .env: APP_VOLUME = this folder's absolute path, KIDSNOTE, TRUSTED_PROXIES, APP_TIMEZONE
docker compose up -d
```

Point your reverse proxy (HTTPS) to `127.0.0.1:18080`, then open the site.

**First login:** `admin` / `admin`. You must change the username and password before anything else.
The admin account only manages accounts, groups and diaries; create regular accounts for writing entries.

### Configuration (environment variables)

| Variable | Default | Description |
|---|---|---|
| `FD_DATA_KEY` | *(empty)* | 32+ random characters. Seals API keys / Google key at rest. Keep a copy; if lost, re-enter the keys in the admin screen. |
| `TRUSTED_PROXIES` | *(empty)* | Proxy IPs/CIDRs whose `X-Forwarded-For` is trusted. Needed behind a reverse proxy for correct rate limiting. |
| `IMMICH_ALLOWED` | `off` | `off`, `public` (internet https addresses only) or `true` (any address, e.g. LAN `http://`). |
| `SESSION_HTTPS_ONLY` | `false` | `true` when served over HTTPS (secure cookies, HSTS). |
| `APP_TIMEZONE` | `Asia/Seoul` | IANA time zone used for photo and calendar dates. |
| `DATABASE_URL` | `sqlite:///./data/family_diary.db` | SQLite database location. |
| `SESSION_SECRET` | *(auto)* | Cookie signing secret. Leave empty: it is generated in `data/.session_secret`. |
| `KIDSNOTE_DIR` | `/import/kidsnote` | Where the Kidsnote backup is mounted (read-only). |
| `DIARY_MAX_VIDEO_SECONDS` | `120` | Longest Immich video that can be attached. |
| `GDRIVE_MAX_VIDEO_SECONDS` | `10` | Longest Google Drive video (originals are streamed). |
| `GOOGLE_CACHE_SECONDS` | `21600` | Google Calendar cache. |
| `GDRIVE_SYNC_SECONDS` | `21600` | Google Drive folder listing refresh. |
| `GOOGLE_SA_FILE` | `/app/data/google_sa.json` | Service account key path (uploaded from the admin screen). |

Check `TRUSTED_PROXIES` by logging in as admin and opening `/api/admin/client-ip`:
`client_ip` should show your phone/PC address, not the proxy's.

### Connecting services

- **Immich** — Admin → Connections. Create a dedicated API key in Immich; *Test connection* reports missing permissions.
  A diary can use its own Immich in Admin → Diaries.
  
| Permission | Used for | Needed |
|---|---|---|
| `asset.read` | Photo search (date, place, smart), photo info, fingerprint checks, search suggestions | **Required** |
| `asset.view` | Thumbnails, previews, video playback | **Required** |
| `person.read` | People search, default person, face images | For people features |
| `tag.read`, `tag.create`, `tag.asset` | Syncing entry tags to Immich tags | If a diary enables tag sync |
| `user.read`, `server.about` | Showing user name / version in the connection test | Optional |



- **Google** — create a service account in Google Cloud, enable *Google Calendar API* and *Google Drive API*,
  download a JSON key and upload it in Admin → Connections.
  Share each calendar / Drive folder with the service account email, then link them per diary in Admin → Diaries.

### Importing parenting app records

#### Google Drive diaries: BabyTime · Kidsnote

Upload as below into the Google Drive folder linked to the diary, then choose the app in **My diaries → Import from parenting app** and press *Preview* → *Import*.
Any number of intermediate folders (daycare, child name, …) is fine.

```text
(Drive folder linked to the diary)/
├─ BabyTime/
│  ├─ diary_2021_desc.txt          ← diary exported from BabyTime (TXT with "desc" in the name)
│  └─ images/
│     ├─ 20210625_101112.jpg       ← photos named in the TXT (same folder or below)
│     └─ …
└─ Kidsnote/
   └─ Daycare/                      ← your own folders (any)
      ├─ Kidsnote_album/
      │  └─ 2021-06-25-Birthday party-511008951/   ← one post = one entry for that day
      │     ├─ text.txt
      │     ├─ photos/  001.jpg  002.jpg …
      │     └─ videos/  001.mp4 …
      └─ Kidsnote_report/
         └─ 2021-06-26-Daily report-511008952/
            ├─ text.txt
            └─ photos/  001.jpg
```

- Kidsnote post folders must be named `YYYY-MM-DD-title-number`. Do not start your own folder names with a date.
- Google Drive videos are streamed as originals, so videos longer than `GDRIVE_MAX_VIDEO_SECONDS` (default 10 s) are not attached.
- Posts and dates already imported are not duplicated when you import again.

#### Immich diaries: Kidsnote backup on the NAS

Creates entries linked to photos already in Immich (**Admin → Tools → Import Kidsnote backup**).

1. Extract the Kidsnote backup on the NAS and mount it **read-only** to `/import/kidsnote` via `${KIDSNOTE}` in compose (same layout as `Kidsnote/` above).
2. Add these permissions to the Immich API key **temporarily**, only while importing:

   | Permission | When |
   |---|---|
   | `asset.download` | Matching identical photos by comparing originals |
   | `asset.upload`, `asset.update` | Uploading files missing in Immich and setting description/date/location |
   | `album.read`, `albumAsset.create` | Adding to a chosen album |

3. Remove them afterwards, or delete the key you created for the import.

### Data and backups

Everything that changes at runtime is in `data/`

| File | Contents |
|---|---|
| `family_diary.db` (+ `-wal`, `-shm`) | All entries, accounts, settings (API keys sealed when `FD_DATA_KEY` is set) |
| `family_diary.db.bak_*` | Automatic copies made before the auto diary runs (latest 3 kept) |
| `.session_secret` | Cookie signing secret (losing it only logs everyone out once) |
| `google_sa.json` | Google service account key (sealed when `FD_DATA_KEY` is set) |

Back up `data/` regularly, preferably with client-side encryption.
Store `FD_DATA_KEY` separately from those backups.

### Tools

```sh
# Explain why a user can or cannot see photo search / location / people in each diary (read-only)
docker exec -it family-diary /opt/venv/bin/python -m app.perm_check <username> [photo-id]
```

### License

[GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
If you modify this code and distribute it or **provide it as a network service**, you must publish your modified source under the same license.
