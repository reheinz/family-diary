/* UI language (한국어 · English · 日本語 · 中文)
 *
 * The UI code is written in Korean; text drawn on screen is replaced using the dictionary below.
 *  - Phrases not in the dictionary stay Korean (add a line to D below to translate more).
 *  - Phrases mixing numbers/names are replaced with P (patterns).
 *  - User-written text such as entry bodies lives inside elements marked data-noi18n and is never translated.
 * Language: saved in the account settings (Menu → Settings → Language), otherwise the browser language (ko/ja/zh, English for anything else). */
(function(){
  'use strict';
  const LANGS = ['ko', 'en', 'ja', 'zh'];
  function browserLang(){
    const n = (navigator.languages && navigator.languages[0] || navigator.language || '').toLowerCase();
    if(n.startsWith('ko')) return 'ko';
    if(n.startsWith('ja')) return 'ja';
    if(n.startsWith('zh')) return 'zh';
    return 'en';
  }
  function pick(){
    try{
      const s = JSON.parse(localStorage.getItem('fd_settings') || '{}');
      if(LANGS.includes(s.lang)) return s.lang;
    }catch(_){}
    return browserLang();
  }
  let lang = pick();

  /* ---------------- Dictionary: [Korean, English, Japanese, Chinese] ---------------- */
  const ROWS = [
    // Common
    ['저장', 'Save', '保存', '保存'],
    ['취소', 'Cancel', 'キャンセル', '取消'],
    ['삭제', 'Delete', '削除', '删除'],
    ['수정', 'Edit', '編集', '编辑'],
    ['확인', 'OK', 'OK', '确定'],
    ['닫기', 'Close', '閉じる', '关闭'],
    ['‹ 닫기', '‹ Close', '‹ 閉じる', '‹ 关闭'],
    ['완료', 'Done', '完了', '完成'],
    ['태그는 저장됐어요.', 'Tags were saved.', 'タグは保存されました。', '标签已保存。'],
    ['일기는 저장됐어요.', 'The entry was saved.', '日記は保存されました。', '日记已保存。'],
    ['다만 Immich 태그 반영에 문제가 있었어요.', 'However, syncing tags to Immich failed.', 'ただし、Immichへのタグ反映に問題がありました。', '但同步标签到 Immich 时出现问题。'],
    ['(다시 저장하면 다시 시도해요)', '(Save again to retry.)', '(再度保存すると再試行します)', '（再次保存即可重试）'],
    ['(저장을 다시 누르면 다시 시도해요)', '(Press Save again to retry.)', '(もう一度保存すると再試行します)', '（再次点击保存即可重试）'],
    ['(폰을 잃어버렸을 때 쓰세요)', '(Use this if you lost a device.)', '(端末を紛失したときに使用してください)', '（设备丢失时使用）'],
    ['번호가 바뀐 사진까지 보려면 한 번 더 눌러 주세요)', 'Press once more to also relink photos whose ID changed.)', '番号が変わった写真も確認するにはもう一度押してください)', '如需同时处理编号变化的照片，请再点击一次）'],
    ['만들기', 'Create', '作成', '创建'],
    ['추가', 'Add', '追加', '添加'],
    ['복사', 'Copy', 'コピー', '复制'],
    ['빼기', 'Remove', '外す', '移除'],
    ['올리기', 'Upload', 'アップロード', '上传'],
    ['바꾸기', 'Change', '変更', '更改'],
    ['다시 시도', 'Retry', '再試行', '重试'],
    ['선택', 'Select', '選択', '选择'],
    ['선택 안 함', 'None', '選択しない', '不选择'],
    ['선택 해제', 'Deselect', '選択解除', '取消选择'],
    ['지우기', 'Delete', '削除', '删除'],
    ['불러오는 중…', 'Loading…', '読み込み中…', '加载中…'],
    ['저장 중…', 'Saving…', '保存中…', '保存中…'],
    ['지우는 중…', 'Deleting…', '削除中…', '删除中…'],
    ['찾는 중…', 'Searching…', '検索中…', '搜索中…'],
    ['하는 중…', 'Working…', '処理中…', '处理中…'],
    ['살펴보는 중…', 'Checking…', '確認中…', '检查中…'],
    ['가져오는 중…', 'Importing…', '取り込み中…', '导入中…'],
    ['저장했어요.', 'Saved.', '保存しました。', '已保存。'],
    ['지웠어요.', 'Deleted.', '削除しました。', '已删除。'],
    ['삭제했어요.', 'Deleted.', '削除しました。', '已删除。'],
    ['요청에 실패했습니다.', 'The request failed.', 'リクエストに失敗しました。', '请求失败。'],
    ['서버 응답이 늦어요. 잠시 뒤 다시 해 주세요.', 'The server is slow to respond. Please try again shortly.', 'サーバーの応答が遅れています。しばらくしてから再度お試しください。', '服务器响应缓慢，请稍后重试。'],
    ['저장하지 못했어요. 다시 눌러 주세요.', 'Could not save. Please try again.', '保存できませんでした。もう一度お試しください。', '保存失败，请重试。'],
    ['결과를 받지 못했어요. 다시 눌러 주세요.', 'No result was received. Please try again.', '結果を受け取れませんでした。もう一度お試しください。', '未收到结果，请重试。'],
    ['삭제 실패:', 'Delete failed:', '削除に失敗しました:', '删除失败：'],
    ['마지막 확인 실패:', 'Last check failed:', '最終確認に失敗しました:', '最后检查失败：'],
    ['이름 없음', 'Unnamed', '名前なし', '未命名'],
    ['기본', 'Default', 'デフォルト', '默认'],
    ['꺼짐', 'Off', 'オフ', '关闭'],
    ['연결됨', 'Connected', '接続済み', '已连接'],
    ['연결 안 됨', 'Not connected', '未接続', '未连接'],
    ['연결 시험', 'Test connection', '接続テスト', '测试连接'],

    // Login · header
    ['키즈노트', 'Kidsnote', 'キッズノート', '儿童笔记'],
    ['키즈노트 백업 폴더(Kidsnote_album, Kidsnote_report 등)를 풀어 둔 그대로 이 일기장의 구글 드라이브 폴더 안에 올려 두세요. 게시글 폴더 하나가 그날 일기 한 편이 되고, 라벨은 Edu 로 붙어요. 이미 가져온 게시글은 다시 가져오지 않아요.', 'Upload the extracted Kidsnote backup folders (Kidsnote_album, Kidsnote_report, …) as they are into this diary\'s Google Drive folder. Each post folder becomes one entry for that day with the Edu label. Posts already imported are skipped.', '展開したキッズノートのバックアップフォルダ(Kidsnote_album、Kidsnote_report など)をそのまま、この日記帳の Google ドライブフォルダに入れてください。投稿フォルダ1つがその日の日記1件になり、ラベルは Edu が付きます。取り込み済みの投稿は再度取り込みません。', '请将解压后的儿童笔记备份文件夹(Kidsnote_album、Kidsnote_report 等)原样上传到此日记本的 Google 云端硬盘文件夹中。每个帖子文件夹成为当天的一篇日记,并加上 Edu 标签。已导入的帖子不会重复导入。'],
    ['키즈노트 게시글 폴더를 찾지 못했어요. 폴더 이름이 "2021-06-25-제목-번호" 형태인지 확인해 주세요.', 'No Kidsnote post folders found. Check that folder names look like "2021-06-25-title-number".', 'キッズノートの投稿フォルダが見つかりません。フォルダ名が「2021-06-25-タイトル-番号」の形式か確認してください。', '未找到儿童笔记帖子文件夹。请确认文件夹名称为“2021-06-25-标题-编号”格式。'],
    ['이 일기장에서 키즈노트 가져오기가 이미 진행 중이에요.', 'A Kidsnote import is already running for this diary.', 'この日記帳ではキッズノートの取り込みがすでに進行中です。', '此日记本的儿童笔记导入已在进行中。'],
    ['가져오는 중 오류가 났어요.', 'An error occurred while importing.', '取り込み中にエラーが発生しました。', '导入时出错。'],
    ['폴더 읽는 중…', 'Reading folders…', 'フォルダを読み込み中…', '正在读取文件夹…'],
    ['글 읽는 중…', 'Reading posts…', '投稿を読み込み中…', '正在读取帖子…'],
    ['일기 만드는 중…', 'Creating entries…', '日記を作成中…', '正在创建日记…'],
    ['구글 드라이브 사진을 Immich 로 바꾸기', 'Replace Google Drive photos with Immich', 'Google ドライブの写真を Immich に置き換え', '将 Google 云端硬盘照片替换为 Immich'],
    ['드라이브 사진을 Immich 에서 찾아 바꾸기', 'Find Drive photos in Immich and replace', 'ドライブの写真を Immich で探して置き換え', '在 Immich 中查找并替换云端硬盘照片'],
    ['사진 출처를 먼저 저장하십시오.', 'Save the photo source first.', '先に写真の取得元を保存してください。', '请先保存照片来源。'],
    ['사진 출처를 Immich 로 바꿔 저장한 뒤 실행하십시오.', 'Change the photo source to Immich and save, then run this.', '写真の取得元を Immich に変更して保存してから実行してください。', '请将照片来源改为 Immich 并保存后再运行。'],
    ['이미 진행 중입니다.', 'Already running.', 'すでに実行中です。', '已在运行中。'],
    ['바꾸는 중 오류가 났어요.', 'An error occurred while replacing.', '置き換え中にエラーが発生しました。', '替换时出错。'],
    ['로그아웃할까요?', 'Sign out?', 'ログアウトしますか？', '要退出登录吗？'],
    ['로그아웃했어요.', 'You have been signed out.', 'ログアウトしました。', '已退出登录。'],
    ['모든 기기에서 로그아웃했어요.', 'You have been signed out on all devices.', 'すべての端末からログアウトしました。', '已在所有设备上退出登录。'],
    ['우리 가족의 기록', 'Our Family Journal', '家族の記録', '我们的家庭日记'],
    ['우리 가족 일기', 'Family Diary', '家族の日記', '家庭日记'],
    ['함께한 순간을 차곡차곡 모아요.', 'Collect the moments you share, one by one.', '一緒に過ごした瞬間を少しずつ残します。', '一点一滴记录我们共同的时光。'],
    ['로그인', 'Sign in', 'ログイン', '登录'],
    ['아이디', 'Username', 'ユーザー名', '用户名'],
    ['비밀번호', 'Password', 'パスワード', '密码'],
    ['+ 쓰기', '+ Write', '+ 書く', '+ 写日记'],
    ['관리', 'Admin', '管理', '管理'],
    ['변경 기록', 'Change log', '変更履歴', '变更记录'],
    ['내 일기장', 'My diaries', 'マイ日記帳', '我的日记本'],
    ['설정', 'Settings', '設定', '设置'],
    ['도움말', 'Help', 'ヘルプ', '帮助'],
    ['비밀번호 바꾸기', 'Change password', 'パスワード変更', '修改密码'],
    ['로그아웃', 'Sign out', 'ログアウト', '退出登录'],
    ['모든 기기에서 로그아웃', 'Sign out of all devices', 'すべての端末からログアウト', '从所有设备退出'],
    ['일기장 바꾸기', 'Switch diary', '日記帳を切り替え', '切换日记本'],
    ['모든 일기장', 'All diaries', 'すべての日記帳', '全部日记本'],
    ['현재 일기장', 'Current diary', '現在の日記帳', '当前日记本'],
    ['관리 → 일기장 열기', 'Admin → Open diaries', '管理 → 日記帳を開く', '管理 → 打开日记本'],
    ['관리자 계정에는 볼 수 있는 일기장이 없어요.', 'Admin accounts have no diaries to view.', '管理者アカウントには閲覧できる日記帳がありません。', '管理员账户没有可查看的日记本。'],
    ['＋ 새 일기장', '＋ New diary', '＋ 新しい日記帳', '＋ 新日记本'],
    ['＋ 새 일기장 만들기', '＋ Create a new diary', '＋ 新しい日記帳を作成', '＋ 新建日记本'],

    // Tabs
    ['타임라인', 'Timeline', 'タイムライン', '时间线'],
    ['달력', 'Calendar', 'カレンダー', '日历'],
    ['사진', 'Photos', '写真', '照片'],
    ['목록', 'List', 'リスト', '列表'],
    ['📅 달력', '📅 Calendar', '📅 カレンダー', '📅 日历'],
    ['☰ 목록', '☰ List', '☰ リスト', '☰ 列表'],

    // Search
    ['검색', 'Search', '検索', '搜索'],
    ['기본(%t 제목 · %c 내용) · #태그', 'Basic (%t title · %c content) · #tag', '基本(%t タイトル · %c 本文) · #タグ', '基本（%t 标题 · %c 内容）· #标签'],
    ['· %p 인물 · %l 장소', '· %p people · %l place', '· %p 人物 · %l 場所', '· %p 人物 · %l 地点'],
    ['· %s 스마트 검색', '· %s smart search', '· %s スマート検索', '· %s 智能搜索'],
    ['사용법 ›', 'How to ›', '使い方 ›', '用法 ›'],
    ['예: %t 생일 && %c 케이크', 'e.g. %t birthday && %c cake', '例: %t 誕生日 && %c ケーキ', '例：%t 生日 && %c 蛋糕'],
    ['👤 인물', '👤 People', '👤 人物', '👤 人物'],
    ['📍 장소', '📍 Place', '📍 場所', '📍 地点'],
    ['✨ 스마트', '✨ Smart', '✨ スマート', '✨ 智能'],
    ['최신순', 'Newest', '新しい順', '最新'],
    ['오래된순', 'Oldest', '古い順', '最早'],
    ['찾은 일기가 없어요.', 'No entries found.', '日記が見つかりません。', '未找到日记。'],
    ['찾은 사진이 없어요.', 'No photos found.', '写真が見つかりません。', '未找到照片。'],
    ['검색 0편', '0 results', '検索 0件', '搜索 0篇'],
    ['검색 0장', '0 results', '検索 0枚', '搜索 0张'],
    ['스마트 0장', 'Smart 0', 'スマート 0枚', '智能 0张'],
    ['%a 나만', '%a only me', '%a 自分のみ', '%a 仅自己'],
    ['이 계정에서는 %s 검색을 쓸 수 없어요.', 'This account cannot use %s search.', 'このアカウントでは %s 検索を使用できません。', '此账户不能使用 %s 搜索。'],
    ['%s 뒤에 찾을 말을 적어 주세요. 예) %s 눈 오는 날 아이', 'Enter search words after %s. e.g. %s snowy day kids', '%s の後に検索語を入力してください。例) %s 雪の日 子ども', '请在 %s 后输入搜索词。例：%s 下雪天 孩子'],
    ['빠르게 이동', 'Quick jump', 'クイック移動', '快速跳转'],

    // Calendar
    ['연·월 선택', 'Choose year and month', '年月を選択', '选择年月'],
    ['이전 분기', 'Previous quarter', '前の四半期', '上一季度'],
    ['이전 달', 'Previous month', '前の月', '上个月'],
    ['다음 달', 'Next month', '次の月', '下个月'],
    ['다음 분기', 'Next quarter', '次の四半期', '下一季度'],
    ['보기 방식', 'View', '表示方法', '显示方式'],
    ['↻ 새로고침', '↻ Refresh', '↻ 更新', '↻ 刷新'],
    ['↻ 불러오는 중…', '↻ Loading…', '↻ 読み込み中…', '↻ 加载中…'],
    ['↻ 받는 중…', '↻ Fetching…', '↻ 取得中…', '↻ 获取中…'],
    ['일기와 구글 일정을 지금 다시 불러와요', 'Reload entries and Google Calendar events now', '日記とGoogleカレンダーの予定を今すぐ再読み込みします', '立即重新加载日记和 Google 日历日程'],
    ['여러 편을 골라 한 번에 지워요', 'Select several entries and delete them at once', '複数の日記を選んで一度に削除します', '选择多篇日记一次删除'],
    ['0편 선택', '0 selected', '0件選択', '已选 0 篇'],
    ['보이는 것 모두', 'All visible', '表示中をすべて', '全部可见项'],
    ['일', 'Sun', '日', '日'],
    ['월', 'Mon', '月', '一'],
    ['화', 'Tue', '火', '二'],
    ['수', 'Wed', '水', '三'],
    ['목', 'Thu', '木', '四'],
    ['금', 'Fri', '金', '五'],
    ['토', 'Sat', '土', '六'],
    ['이 날은 일정도 일기도 없어요.', 'No events or entries on this day.', 'この日は予定も日記もありません。', '这一天没有日程也没有日记。'],
    ['+ 이날 일기쓰기', '+ Write for this day', '+ この日の日記を書く', '+ 写这一天的日记'],
    ['아직 일기가 없어요.', 'No entries yet.', 'まだ日記がありません。', '还没有日记。'],
    ['아직 일기에 올린 사진이 없어요.', 'No photos in entries yet.', 'まだ日記に写真がありません。', '日记中还没有照片。'],
    ['자동 일기', 'Auto diary', '自動日記', '自动日记'],
    ['일정', 'Event', '予定', '日程'],
    ['일상', 'Daily', '日常', '日常'],
    ['구글 캘린더 일정', 'Google Calendar events', 'Googleカレンダーの予定', 'Google 日历日程'],
    ['구글 일정을 불러오지 못했습니다. 라벨은 직접 선택할 수 있습니다.', 'Could not load Google Calendar events. You can choose labels manually.', 'Googleの予定を読み込めませんでした。ラベルは手動で選択できます。', '无法加载 Google 日程。可以手动选择标签。'],
    ['구글 캘린더 일정을 불러오지 못했어요:', 'Could not load Google Calendar events:', 'Googleカレンダーの予定を読み込めませんでした:', '无法加载 Google 日历日程：'],
    ['일부 캘린더를 읽지 못했어요:', 'Some calendars could not be read:', '一部のカレンダーを読み込めませんでした:', '部分日历无法读取：'],
    ['로그인 비밀번호 입력', 'Enter your password', 'ログインパスワードを入力', '输入登录密码'],
    ['비밀번호를 입력하세요.', 'Enter your password.', 'パスワードを入力してください。', '请输入密码。'],
    ['사진 또는 제목 중 하나를 고르세요.', 'Choose photos or titles (or both).', '写真またはタイトルのいずれかを選択してください。', '请至少选择照片或标题之一。'],
    ['실행 중입니다. 몇 분 걸릴 수 있어요…', 'Running. This may take a few minutes…', '実行中です。数分かかる場合があります…', '正在运行，可能需要几分钟…'],
    ['먼저 날짜를 선택해 주세요.', 'Select a date first.', '先に日付を選択してください。', '请先选择日期。'],

    // Entry view
    ['‹ 목록', '‹ List', '‹ リスト', '‹ 列表'],
    ['‹ 이전 일기', '‹ Previous', '‹ 前の日記', '‹ 上一篇'],
    ['다음 일기 ›', 'Next ›', '次の日記 ›', '下一篇 ›'],
    ['일기 보기', 'View entry', '日記を見る', '查看日记'],
    ['전체 내용을 불러오는 중…', 'Loading full entry…', '全文を読み込み中…', '正在加载全文…'],
    ['사진 정보', 'Photo info', '写真情報', '照片信息'],
    ['이전 사진', 'Previous photo', '前の写真', '上一张'],
    ['다음 사진', 'Next photo', '次の写真', '下一张'],
    ['촬영 일시', 'Taken', '撮影日時', '拍摄时间'],
    ['촬영 일시 정보 없음', 'No date information', '撮影日時情報なし', '无拍摄时间信息'],
    ['위치', 'Location', '場所', '位置'],
    ['인물', 'People', '人物', '人物'],
    ['지도에서 크게 보기 ↗', 'Open larger map ↗', '地図で大きく表示 ↗', '在地图上查看 ↗'],
    ['메타데이터를 불러오는 중…', 'Loading metadata…', 'メタデータを読み込み中…', '正在加载元数据…'],
    ['(사진 일기)', '(Photo entry)', '(写真日記)', '（照片日记）'],
    ['이 사진은 다른 일기장의 일기에 붙어 있어요. 위쪽 제목을 눌러 일기장을 바꿔 보세요.', 'This photo belongs to an entry in another diary. Tap the title at the top to switch diaries.', 'この写真は別の日記帳の日記に付いています。上部のタイトルをタップして日記帳を切り替えてください。', '此照片属于其他日记本中的日记。请点击顶部标题切换日记本。'],
    ['이 사진이 붙은 일기를 찾지 못했어요.', 'The entry for this photo was not found.', 'この写真が付いた日記が見つかりません。', '未找到包含此照片的日记。'],
    ['🔒 나만 볼 수 있어요. 함께 쓰는 가족도 못 봐요.', '🔒 Only you can see this. Co-writers cannot see it either.', '🔒 自分だけが見られます。共同で書く家族も見られません。', '🔒 仅自己可见，共同写作的家人也看不到。'],

    // Compose
    ['새 일기 작성', 'New entry', '新しい日記', '新建日记'],
    ['일기 수정', 'Edit entry', '日記を編集', '编辑日记'],
    ['일기 쓰기', 'Write entries', '日記を書く', '写日记'],
    ['일기장', 'Diary', '日記帳', '日记本'],
    ['일기 날짜', 'Date', '日付', '日期'],
    ['제목', 'Title', 'タイトル', '标题'],
    ['예: 공주 여행', 'e.g. Trip to Gongju', '例: 公州旅行', '例：公州旅行'],
    ['일정 라벨 선택', 'Choose event labels', '予定ラベルを選択', '选择日程标签'],
    ['일정이 없는 날은 라벨을 선택하지 않으면 회색 점(일상)으로 표시됩니다.', 'On days without events, entries with no label are shown with a gray dot (daily).', '予定のない日にラベルを選ばない場合、灰色の点(日常)で表示されます。', '没有日程的日子如果不选标签，将显示为灰点（日常）。'],
    ['선택한 라벨은 타임라인 제목 옆에 같은 색상의 점으로 표시됩니다.', 'Selected labels appear as dots of the same color next to the timeline title.', '選択したラベルは、タイムラインのタイトル横に同じ色の点で表示されます。', '所选标签会以相同颜色的圆点显示在时间线标题旁。'],
    ['공개 범위', 'Visibility', '公開範囲', '公开范围'],
    ['공개 범위 선택', 'Choose visibility', '公開範囲を選択', '选择公开范围'],
    ['🔒 나만', '🔒 Only me', '🔒 自分のみ', '🔒 仅自己'],
    ['🔒 나만 보기', '🔒 Only me', '🔒 自分のみ', '🔒 仅自己可见'],
    ['나만 보기', 'Only me', '自分のみ', '仅自己可见'],
    ['작성자가 없는 일기는 나만 보기로 할 수 없어요', 'Entries without an author cannot be set to only me', '作成者のいない日記は「自分のみ」に設定できません', '没有作者的日记不能设为仅自己可见'],
    ['태그', 'Tags', 'タグ', '标签'],
    ['태그 입력 후 띄어쓰기·Enter', 'Type a tag, then Space or Enter', 'タグを入力してスペースまたはEnter', '输入标签后按空格或回车'],
    ['+ 태그 추가', '+ Add tag', '+ タグを追加', '+ 添加标签'],
    ['✎ 태그 수정', '✎ Edit tags', '✎ タグを編集', '✎ 编辑标签'],
    ['태그는 일기 하나에 20개까지 붙일 수 있어요.', 'An entry can have up to 20 tags.', '1つの日記に付けられるタグは20個までです。', '每篇日记最多可添加 20 个标签。'],
    ['태그를 저장하지 못했어요:', 'Could not save tags:', 'タグを保存できませんでした:', '无法保存标签：'],
    ['일기', 'Entry', '日記', '日记'],
    ['오늘의 이야기를 적어보세요.', 'Write about your day.', '今日の出来事を書いてみましょう。', '写下今天的故事吧。'],
    ['사진 고르기 (', 'Choose photos (', '写真を選択 (', '选择照片（'],
    ['장 선택)', ' selected)', '枚選択)', '张已选）'],
    ['전체 인물 포함', 'Include all people', 'すべての人物を含める', '包含所有人物'],
    ['당일', 'Same day', '当日', '当天'],
    ['3일', '3 days', '3日', '3天'],
    ['5일', '5 days', '5日', '5天'],
    ['이전', 'Before', '前', '之前'],
    ['이후', 'After', '後', '之后'],
    ['검색 기간', 'Search period', '検索期間', '搜索期间'],
    ['검색 방향', 'Search direction', '検索方向', '搜索方向'],
    ['사진 불러오기', 'Load photos', '写真を読み込む', '加载照片'],
    ['↻ 드라이브 새로고침', '↻ Refresh Drive', '↻ ドライブを更新', '↻ 刷新云端硬盘'],
    ['드라이브에 방금 올린 사진이 안 보일 때', 'Use when photos just uploaded to Drive do not appear', 'ドライブに今アップロードした写真が表示されないとき', '刚上传到云端硬盘的照片未显示时'],
    ['기준 날짜부터 이후 1일', '1 day from the base date', '基準日から1日', '自基准日起 1 天'],
    ['직접 기간 지정', 'Custom range', '期間を指定', '自定义期间'],
    ['시작일', 'Start date', '開始日', '开始日期'],
    ['종료일', 'End date', '終了日', '结束日期'],
    ['추가 사진 불러오기', 'Load more photos', '追加の写真を読み込む', '加载更多照片'],
    ['추가 사진 불러오는 중…', 'Loading more photos…', '追加の写真を読み込み中…', '正在加载更多照片…'],
    ['사진을 불러오는 중…', 'Loading photos…', '写真を読み込み中…', '正在加载照片…'],
    ['날짜를 선택해 주세요.', 'Select a date.', '日付を選択してください。', '请选择日期。'],
    ['시작일이 종료일보다 늦습니다.', 'The start date is after the end date.', '開始日が終了日より後になっています。', '开始日期晚于结束日期。'],
    ['기간 검색은 시작일과 종료일을 모두 입력해 주세요.', 'Enter both a start date and an end date.', '期間検索には開始日と終了日の両方を入力してください。', '期间搜索请同时输入开始和结束日期。'],
    ['사진 검색 기간은 최대 7일(시작일과 종료일 포함)까지 가능합니다.', 'The photo search range can be up to 7 days (inclusive).', '写真の検索期間は最大7日間(開始日と終了日を含む)です。', '照片搜索期间最长 7 天（含起止日）。'],
    ['해당 날짜/기간에 조건에 맞는 사진이 없습니다.', 'No matching photos for this date or range.', '該当する日付・期間に条件に合う写真がありません。', '该日期/期间没有符合条件的照片。'],
    ['제목, 내용 또는 사진 중 하나 이상 입력해 주세요.', 'Enter a title, content, or photos.', 'タイトル、本文、写真のいずれかを入力してください。', '请至少输入标题、内容或照片之一。'],
    ['D-Day는 정수로 입력해 주세요.', 'Enter D-Day as a whole number.', 'D-Dayは整数で入力してください。', 'D-Day 请输入整数。'],
    ['예: 1200', 'e.g. 1200', '例: 1200', '例：1200'],
    ['키', 'Height', '身長', '身高'],
    ['몸무게', 'Weight', '体重', '体重'],
    ['머리둘레', 'Head circumference', '頭囲', '头围'],
    ['사진 확인을 못 했어요:', 'Could not check photos:', '写真を確認できませんでした:', '无法检查照片：'],
    ['일기는 저장됐어요. 다만 Immich 태그 반영에 문제가 있었어요.\n(저장을 다시 누르면 다시 시도해요)', 'The entry was saved, but syncing tags to Immich failed.\n(Press Save again to retry.)', '日記は保存されましたが、Immichへのタグ反映に問題がありました。\n(もう一度保存すると再試行します)', '日记已保存，但同步标签到 Immich 时出现问题。\n（再次点击保存即可重试）'],
    ['태그는 저장됐어요. 다만 Immich 태그 반영에 문제가 있었어요.\n(다시 저장하면 다시 시도해요)', 'Tags were saved, but syncing them to Immich failed.\n(Save again to retry.)', 'タグは保存されましたが、Immichへの反映に問題がありました。\n(再度保存すると再試行します)', '标签已保存，但同步到 Immich 时出现问题。\n（再次保存即可重试）'],
    ['Immich 반영 중…', 'Syncing to Immich…', 'Immichに反映中…', '正在同步到 Immich…'],
    ['Immich 태그 반영 중…', 'Syncing tags to Immich…', 'Immichにタグを反映中…', '正在同步标签到 Immich…'],

    // List selection delete
    ['선택', 'Select', '選択', '选择'],
    ['여러 편 지우기', 'Delete multiple', '複数削除', '批量删除'],

    // Settings
    ['글자 크기', 'Text size', '文字サイズ', '字体大小'],
    ['일기 본문이 이 크기로 보입니다. 오늘은 가족과 함께 즐거운 하루를 보냈어요.', 'Entries will appear at this size. We had a wonderful day with the family.', '日記の本文はこのサイズで表示されます。今日は家族と楽しい一日を過ごしました。', '日记正文将以此大小显示。今天和家人度过了愉快的一天。'],
    ['배경색', 'Background', '背景色', '背景色'],
    ['달력 탭 기본 보기', 'Default calendar view', 'カレンダータブの既定表示', '日历标签默认视图'],
    ['일기가 많지 않으면 목록이 보기 편해요. 달력 탭 위의 달력/목록 버튼으로 언제든 바꿀 수 있어요.', 'If you have few entries, the list view may be easier. You can switch any time with the Calendar/List buttons.', '日記が少ない場合はリストが見やすいです。カレンダー/リストボタンでいつでも切り替えられます。', '日记不多时列表更方便。可随时用日历/列表按钮切换。'],
    ['아주 작게', 'Extra small', '極小', '特小'],
    ['작게', 'Small', '小', '小'],
    ['보통', 'Normal', '標準', '标准'],
    ['크게', 'Large', '大', '大'],
    ['아주 크게', 'Extra large', '特大', '特大'],
    ['다크 모드', 'Dark mode', 'ダークモード', '深色模式'],
    ['회색', 'Gray', 'グレー', '灰色'],
    ['연초록', 'Light green', 'ライトグリーン', '浅绿'],
    ['연핑크', 'Light pink', 'ライトピンク', '浅粉'],
    ['연하늘', 'Light blue', 'ライトブルー', '浅蓝'],
    ['언어', 'Language', '言語', '语言'],
    ['위치·인물', 'Location & people', '位置・人物', '位置与人物'],
    ['주인이 끔', 'Off by owner', 'オーナーがオフ', '所有者已关闭'],
    ['일기장 주인도 사진 검색', 'Owner can also search photos', 'オーナーも写真検索可', '所有者也可搜索照片'],
    ['위치·인물 권한이 없는 구성원에게 공개 (최대)', 'Visible to members without location & people access (maximum)', '位置・人物の権限がないメンバーへの公開(上限)', '对无位置与人物权限成员的公开（上限）'],
    ['위치', 'Location', '位置', '位置'],
    ['변경 기록 보기 (관리자가 바꾼 기록)', 'View change log (admin changes)', '変更履歴を表示(管理者の変更)', '查看变更记录（管理员的更改）'],
    ['사진 검색·위치·인물 권한은 관리 → 일기장에서 일기장마다 정합니다.', 'Photo search and location & people access are set per diary in Admin → Diaries.', '写真検索・位置・人物の権限は管理 → 日記帳で日記帳ごとに設定します。', '照片搜索及位置与人物权限在“管理 → 日记本”中按日记本设置。'],
    ['관리자가 정한 범위보다 좁게만 바꿀 수 있어요.', 'You can only narrow it within the limit set by the administrator.', '管理者が定めた範囲より狭くのみ変更できます。', '只能在管理员设定的范围内收窄。'],
    ['위치·인물 권한이 없는 구성원에게 위치', 'Location for members without location & people access', '位置・人物の権限がないメンバーへの位置', '对无权限成员显示位置'],
    ['위치·인물 권한이 없는 구성원에게 인물', 'People for members without location & people access', '位置・人物の権限がないメンバーへの人物', '对无权限成员显示人物'],
    ['일기장 주인도', 'Diary owner also has', '日記帳のオーナーにも', '日记本所有者也有'],
    ['위치·인물 권한이 없을 때 공개 (최대)', 'Shown without location / people access (maximum)', '位置・人物の権限がないときの公開(上限)', '无位置/人物权限时的公开（上限）'],
    ['위치 권한이 없는 구성원에게 위치', 'Location for members without location access', '位置の権限がないメンバーへの位置', '对无位置权限成员显示的位置'],
    ['인물 권한이 없는 구성원에게 인물', 'People for members without people access', '人物の権限がないメンバーへの人物', '对无人物权限成员显示的人物'],
    ['"함께 쓰기"를 켠 그룹의 구성원(일기 쓰기 역할)은 이 일기장에 쓰고 서로 고칠 수 있습니다. "사진 검색"은 이 일기장의 Immich 를 검색합니다(사진 고르기·자동 일기·스마트·장소·비슷한 사진, 일기에 없는 사진). "위치"는 사진의 정확한 위치, "인물"은 사진 속 인물(이름·나이·얼굴)과 인물 검색입니다. 셋은 서로 따로이며, 꺼져 있으면 아래 공개 범위대로 보입니다. 모두 관리자가 허용하는 한도이고, 일기장 주인은 이 안에서 끌 수만 있습니다.',
     'Members (writers) of groups with "Co-write" can write in this diary and edit each other\'s entries. "Photo search" searches this diary\'s Immich (photo picking, auto diary, smart/place search, similar photos, photos not in any entry). "Location" shows exact photo locations; "People" shows people in photos (name, age, face) and allows people search. The three are independent; when off, the visibility below applies. All are limits set by the administrator, and the diary owner can only turn them off.',
     '「共同作成」を有効にしたグループのメンバー(日記作成ロール)は、この日記帳に書き込み、互いに編集できます。「写真検索」はこの日記帳のImmichを検索します(写真選択・自動日記・スマート/場所検索・似た写真・日記にない写真)。「位置」は写真の正確な位置、「人物」は写真の人物(名前・年齢・顔)と人物検索です。3つは互いに独立しており、オフの場合は下の公開範囲で表示されます。いずれも管理者が許可する上限で、日記帳のオーナーはこの中でオフにすることだけができます。',
     '开启“共同写作”的群组成员（写作角色）可以在此日记本中写作并互相编辑。“照片搜索”可搜索此日记本的 Immich（选择照片、自动日记、智能/地点搜索、相似照片、未附加到日记的照片）。“位置”显示照片的精确位置，“人物”显示照片中的人物（姓名、年龄、面孔）并可按人物搜索。三者相互独立，关闭时按下方的公开范围显示。均为管理员允许的上限，日记本所有者只能在此范围内关闭。'],
    ['사진 검색: 이 일기장의 사진 고르기·자동 일기·스마트·장소 검색 · 위치: 사진의 정확한 위치 · 인물: 사진 속 인물과 인물 검색. 관리자가 허용한 그룹에만 보이며, 여기서는 끌 수만 있어요.',
     'Photo search: photo picking, auto diary, smart/place search in this diary · Location: exact photo location · People: people in photos and people search. Shown only for groups the administrator allowed; here you can only turn them off.',
     '写真検索: この日記帳の写真選択・自動日記・スマート/場所検索 · 位置: 写真の正確な位置 · 人物: 写真の人物と人物検索。管理者が許可したグループにのみ表示され、ここではオフにすることだけができます。',
     '照片搜索：此日记本的选择照片、自动日记、智能/地点搜索 · 位置：照片的精确位置 · 人物：照片中的人物及人物搜索。仅对管理员允许的群组显示，此处只能关闭。'],
    ['전용 Immich', 'Dedicated Immich', '専用Immich', '专用 Immich'],
    ['사진 출처: 전용 Immich', 'Photo source: dedicated Immich', '写真のソース: 専用Immich', '照片来源：专用 Immich'],
    ['주인', 'Owner', 'オーナー', '所有者'],
    ['주소', 'URL', 'URL', '地址'],
    ['키를 만든 Immich 계정의 사진만 표시됩니다. 주소와 키를 먼저 저장한 뒤 사진 출처를 변경하여 저장하십시오.', 'Only photos of the Immich account that created the key are shown. Save the URL and key first, then change the photo source and save.', 'キーを作成したImmichアカウントの写真のみ表示されます。URLとキーを先に保存してから写真のソースを変更して保存してください。', '仅显示创建密钥的 Immich 账户的照片。请先保存地址和密钥，再更改照片来源并保存。'],
    ['위치·인물 권한이 없을 때', 'Without location / people access', '位置・人物の権限がないとき', '无位置/人物权限时'],
    ['위 표에서 위치·인물이 꺼진 구성원에게 표시할 범위(최대)입니다. 사진 검색과는 무관합니다.', 'The maximum shown to members whose Location / People boxes above are off. Independent of photo search.', '上の表の位置・人物がオフのメンバーに見せる範囲(上限)です。写真検索とは無関係です。', '上表中位置/人物关闭的成员可见的范围（上限）。与照片搜索无关。'],
    ['사진 출처와 사진 검색·위치·인물 권한은 일기장을 만든 뒤 이 화면에서 설정합니다.', 'Photo source and photo search / location / people access are set on this screen after creating the diary.', '写真のソースと写真検索・位置・人物の権限は、作成後にこの画面で設定します。', '照片来源及照片搜索/位置/人物权限在创建后于此画面设置。'],
    ['✓ 저장됨', '✓ Saved', '✓ 保存しました', '✓ 已保存'],
    ['✓ 완료', '✓ Done', '✓ 完了', '✓ 完成'],
    ['휴지통', 'Trash', 'ゴミ箱', '回收站'],
    ['복원', 'Restore', '復元', '恢复'],
    ['완전 삭제', 'Delete permanently', '完全に削除', '永久删除'],
    ['기존 일기장의 라벨도 복원됩니다.', 'The label on existing diary entries will also be restored.', '既存の日記のラベルも復元されます。', '现有日记的标签也将恢复。'],
    ['기존 일기장의 라벨이 완전히 삭제됩니다.', 'The label will be permanently removed from existing diary entries.', '既存の日記のラベルが完全に削除されます。', '现有日记的标签将被永久删除。'],
    ['복원했습니다.', 'Restored.', '復元しました。', '已恢复。'],
    ['완전히 삭제했습니다.', 'Deleted permanently.', '完全に削除しました。', '已永久删除。'],
    ['라벨은 12개까지입니다. 다른 라벨을 지운 뒤 복원하십시오.', 'Up to 12 labels. Remove another label before restoring.', 'ラベルは12個までです。別のラベルを削除してから復元してください。', '标签最多 12 个。请先删除其他标签再恢复。'],
    ['라벨을 지우면 휴지통으로 이동하며, 그 라벨이 붙은 일기는 그대로 유지됩니다.', 'A removed label moves to the trash; entries with that label are kept.', 'ラベルを削除するとゴミ箱に移動し、そのラベルが付いた日記はそのまま残ります。', '删除的标签会移到回收站，带有该标签的日记保持不变。'],
    ['휴지통에서 복원하면 일기에 다시 표시됩니다.', 'Restoring from the trash shows it on the entries again.', 'ゴミ箱から復元すると日記に再び表示されます。', '从回收站恢复后将重新显示在日记上。'],
    ['라벨 이름을 바꾸면 새 라벨이 되고 이전 이름은 휴지통에 남습니다.', 'Renaming creates a new label; the old name stays in the trash.', 'ラベル名を変更すると新しいラベルになり、以前の名前はゴミ箱に残ります。', '重命名会创建新标签，旧名称保留在回收站。'],
    ['주인이 뺌', 'Removed by owner', 'オーナーが外した', '所有者已移除'],
    ['관리자가 연결한 그룹이 없습니다 — 나만 보는 일기장입니다.', 'No groups connected by the administrator — this is a private diary.', '管理者が接続したグループはありません — 自分だけの日記です。', '管理员未连接任何群组 — 这是仅自己可见的日记。'],
    ['대략 (약 1km)', 'Approximate (about 1 km)', 'おおよそ(約1km)', '大致（约 1 公里）'],
    ['보통 (약 100m)', 'Medium (about 100 m)', '標準(約100m)', '中等（约 100 米）'],
    ['정확히 (약 10m)', 'Precise (about 10 m)', '正確(約10m)', '精确（约 10 米）'],
    ['정확히', 'Precise', '正確', '精确'],
    ['대략', 'Approximate', 'おおよそ', '大致'],
    ['대략만', 'Approximate', 'おおよそ', '大致'],
    ['안 보임', 'Hidden', '非表示', '不显示'],
    ['보임', 'Shown', '表示', '显示'],
    ['이 일기장 전용 Immich', 'Dedicated Immich for this diary', 'この日記帳専用のImmich', '此日记本专用 Immich'],
    ['Immich (기본)', 'Immich (default)', 'Immich(既定)', 'Immich（默认）'],
    ['Immich (기본, 연결 안 됨)', 'Immich (default, not connected)', 'Immich(既定、未接続)', 'Immich（默认，未连接）'],
    ['전용 Immich 주소', 'Dedicated Immich URL', '専用ImmichのURL', '专用 Immich 地址'],
    ['전용 Immich API 키', 'Dedicated Immich API key', '専用ImmichのAPIキー', '专用 Immich API 密钥'],
    ['주소·키 저장', 'Save URL & key', 'URL・キーを保存', '保存地址和密钥'],
    ['주소·키 지우기', 'Remove URL & key', 'URL・キーを削除', '删除地址和密钥'],
    ['사진 검색', 'Photo search', '写真検索', '照片搜索'],
    ['사진 출처: 이 일기장 전용 Immich', 'Photo source: dedicated Immich', '写真のソース: 専用Immich', '照片来源：专用 Immich'],
    ['다른 Immich 에 있는 사진은 이 일기장에 붙일 수 없어요.', 'Photos from another Immich cannot be attached to this diary.', '別のImmichの写真はこの日記帳に添付できません。', '其他 Immich 中的照片不能附加到此日记本。'],
    ['이 일기장의 Immich 에 없는 사진이 들어 있어요.', 'Some photos are not in this diary\'s Immich.', 'この日記帳のImmichにない写真が含まれています。', '包含此日记本 Immich 中不存在的照片。'],
    ['연장', 'Extend', '延長', '延长'],
    ['관리자 계정은 5분 동안 사용하지 않으면 자동으로 로그아웃됩니다.', 'Admin accounts are signed out automatically after 5 minutes of inactivity.', '管理者アカウントは5分間操作がないと自動的にログアウトされます。', '管理员账户 5 分钟无操作将自动退出登录。'],
    ['다시 로그인해 주세요.', 'Please sign in again.', '再度ログインしてください。', '请重新登录。'],
    ['🔍 비슷한 사진 찾기', '🔍 Find similar photos', '🔍 似た写真を探す', '🔍 查找相似照片'],
    ['비슷한 사진을 찾지 못했어요.', 'No similar photos found.', '似た写真が見つかりませんでした。', '未找到相似照片。'],
    ['Immich 사진만 비슷한 사진을 찾을 수 있어요.', 'Similar photo search works only for Immich photos.', '似た写真の検索はImmichの写真のみ対応しています。', '仅 Immich 照片支持查找相似照片。'],
    ['이 사진은 비슷한 사진을 찾을 수 없어요.', 'Similar photos cannot be searched for this photo.', 'この写真では似た写真を検索できません。', '无法为此照片查找相似照片。'],
    ['Immich 에서 이 사진의 스마트 검색 분석이 아직 안 됐거나, Immich 버전이 낮아요(최신 버전 필요).', 'Immich has not analyzed this photo for smart search yet, or the Immich version is too old (latest required).', 'Immichでこの写真のスマート検索の分析がまだ完了していないか、Immichのバージョンが古いです(最新版が必要)。', 'Immich 尚未完成此照片的智能搜索分析，或 Immich 版本过旧（需要最新版本）。'],
    ['가', 'A', 'あ', '字'],
    ['자동 (브라우저 언어)', 'Auto (browser language)', '自動(ブラウザの言語)', '自动（浏览器语言）'],

    // Password
    ['처음 설정', 'Initial setup', '初期設定', '初始设置'],
    ['처음 설치한 관리자 계정이에요. 아이디와 비밀번호를 바꿔야 쓸 수 있어요. 바꾼 아이디·비밀번호는 잊지 않게 따로 적어 두세요.', 'This is the initial admin account. Change the username and password to continue. Write them down somewhere safe.', '初期設定の管理者アカウントです。ユーザー名とパスワードを変更すると使用できます。変更した内容は忘れないよう控えておいてください。', '这是初始管理员账户。请修改用户名和密码后使用，并妥善记下新的用户名和密码。'],
    ['새 아이디 (영문·숫자·. _ -, 3자 이상)', 'New username (letters, digits, . _ -, at least 3)', '新しいユーザー名(英数字・. _ -、3文字以上)', '新用户名（字母、数字、. _ -，至少 3 个字符）'],
    ['지금 비밀번호', 'Current password', '現在のパスワード', '当前密码'],
    ['새 비밀번호 (8자 이상)', 'New password (at least 8 characters)', '新しいパスワード(8文字以上)', '新密码（至少 8 位）'],
    ['새 비밀번호 한 번 더', 'Confirm new password', '新しいパスワード(確認)', '再次输入新密码'],
    ['바꾸면 다른 기기의 로그인은 모두 끊겨요.', 'Changing it signs you out on all other devices.', '変更すると他の端末のログインはすべて解除されます。', '修改后其他设备将全部退出登录。'],
    ['새 비밀번호 두 칸이 서로 달라요.', 'The new passwords do not match.', '新しいパスワードが一致しません。', '两次输入的新密码不一致。'],
    ['8자 이상', 'At least 8 characters', '8文字以上', '至少 8 位'],
    ['영문·숫자 3자 이상', 'Letters/digits, at least 3', '英数字3文字以上', '字母或数字，至少 3 位'],
    ['이 기기를 포함해 내 계정으로 로그인된 모든 폰·PC에서 로그아웃할까요?\n(폰을 잃어버렸을 때 쓰세요)', 'Sign out of every phone and PC signed in to your account, including this one?\n(Use this if you lost a device.)', 'この端末を含め、このアカウントでログインしているすべてのスマホ・PCからログアウトしますか?\n(端末を紛失したときに使用してください)', '要从包括本机在内、使用此账户登录的所有手机和电脑退出吗？\n（设备丢失时使用）'],

    // Admin common
    ['계정', 'Accounts', 'アカウント', '账户'],
    ['그룹', 'Groups', 'グループ', '群组'],
    ['도구', 'Tools', 'ツール', '工具'],
    ['연결', 'Connections', '接続', '连接'],
    ['계정 추가', 'Add account', 'アカウントを追加', '添加账户'],
    ['계정을 만들었어요.', 'Account created.', 'アカウントを作成しました。', '已创建账户。'],
    ['표시 이름', 'Display name', '表示名', '显示名称'],
    ['역할', 'Role', '役割', '角色'],
    ['보기만', 'Viewer', '閲覧のみ', '仅查看'],
    ['어드민', 'Admin', '管理者', '管理员'],
    ['사용 중', 'Active', '使用中', '启用'],
    ['비밀번호 다시 정하기', 'Reset password', 'パスワードを再設定', '重置密码'],
    ['바꿀 때만 새 비밀번호 (8자 이상)', 'New password, only to change it (at least 8)', '変更時のみ新しいパスワード(8文字以上)', '仅修改时输入新密码（至少 8 位）'],
    ['비밀번호를 다시 정하거나 사용 중지하면 그 계정의 모든 기기에서 바로 로그아웃됩니다.', 'Resetting the password or deactivating an account signs it out on all devices immediately.', 'パスワードの再設定または使用停止を行うと、そのアカウントはすべての端末から即座にログアウトされます。', '重置密码或停用账户后，该账户将立即在所有设备上退出登录。'],
    ['만든 뒤 "그룹" 탭에서 그룹에 넣고, "일기장" 탭에서 그룹을 일기장에 연결해야 일기가 보입니다.', 'After creating it, add the account to a group on the Groups tab and link the group to a diary on the Diaries tab.', '作成後、「グループ」タブでグループに追加し、「日記帳」タブでグループを日記帳に接続すると日記が表示されます。', '创建后，请在“群组”中加入群组，并在“日记本”中将群组连接到日记本，才能看到日记。'],
    ['예: 외할머니', 'e.g. Grandma', '例: おばあちゃん', '例：外婆'],
    ['그룹 이름', 'Group name', 'グループ名', '群组名称'],
    ['그룹 추가', 'Add group', 'グループを追加', '添加群组'],
    ['그룹을 만들었어요.', 'Group created.', 'グループを作成しました。', '已创建群组。'],
    ['구성원', 'Members', 'メンバー', '成员'],
    ['예: 외가 친척', 'e.g. Relatives', '例: 母方の親戚', '例：外婆家亲戚'],
    ['핵심 가족', 'Core family', 'コアファミリー', '核心家庭'],
    ['핵심 가족 (일기에 없는 사진 보기, 사진 검색)', 'Core family (photos not in entries, photo search)', 'コアファミリー(日記にない写真の閲覧、写真検索)', '核心家庭（查看日记外照片、照片搜索）'],
    ['사진 위치·인물 다 보기', 'Full photo location & people', '写真の位置・人物をすべて表示', '完整显示照片位置和人物'],
    ['사진 위치·인물 다 보기 (정확한 위치, 사진 속 인물 이름·나이·얼굴)', 'Full photo location & people (exact location, names, ages, faces)', '写真の位置・人物をすべて表示(正確な位置、人物の名前・年齢・顔)', '完整显示照片位置和人物（精确位置、人物姓名、年龄、面孔）'],
    ['일기장 이름', 'Diary name', '日記帳名', '日记本名称'],
    ['일기장 추가', 'Add diary', '日記帳を追加', '添加日记本'],
    ['새 일기장 만들기', 'Create a new diary', '新しい日記帳を作成', '新建日记本'],
    ['일기장을 만들었어요.', 'Diary created.', '日記帳を作成しました。', '已创建日记本。'],
    ['일기장을 만들었어요. 그룹과 라벨을 확인해 주세요.', 'Diary created. Please check its groups and labels.', '日記帳を作成しました。グループとラベルを確認してください。', '已创建日记本，请确认群组和标签。'],
    ['예: 여행 일기장', 'e.g. Travel diary', '例: 旅行日記帳', '例：旅行日记本'],
    ['예: 회사·프로젝트A', 'e.g. Work·Project A', '例: 会社・プロジェクトA', '例：公司·项目A'],
    ['주인 (그룹·라벨·설정을 직접 관리)', 'Owner (manages groups, labels, settings)', 'オーナー(グループ・ラベル・設定を管理)', '所有者（管理群组、标签和设置）'],
    ['(주인 없음 — 어드민만 관리)', '(No owner — admin only)', '(オーナーなし — 管理者のみ管理)', '（无所有者 — 仅管理员管理）'],
    ['이 일기장을 보는 그룹', 'Groups that can view this diary', 'この日記帳を閲覧するグループ', '可查看此日记本的群组'],
    ['보기', 'View', '閲覧', '查看'],
    ['함께 쓰기', 'Co-write', '共同作成', '共同写作'],
    ['"함께 쓰기"를 켠 그룹의 구성원(일기 쓰기 역할)은 이 일기장에 쓰고 서로 고칠 수 있습니다. 끄면 보기만 합니다.', 'Members (writers) of groups with "Co-write" can write in this diary and edit each other\'s entries. Otherwise they can only view.', '「共同作成」をオンにしたグループのメンバー(日記作成の役割)は、この日記帳に書き込み、互いに編集できます。オフの場合は閲覧のみです。', '开启“共同写作”的群组成员（写日记角色）可以在此日记本中写作并互相编辑；关闭则只能查看。'],
    ['사진 출처', 'Photo source', '写真のソース', '照片来源'],
    ['구글 드라이브 폴더', 'Google Drive folder', 'Googleドライブのフォルダ', 'Google 云端硬盘文件夹'],
    ['사진 없음 (글만)', 'No photos (text only)', '写真なし(テキストのみ)', '无照片（仅文字）'],
    ['구글 드라이브 폴더 (링크 또는 폴더 번호)', 'Google Drive folder (link or folder ID)', 'Googleドライブのフォルダ(リンクまたはID)', 'Google 云端硬盘文件夹（链接或 ID）'],
    ['저장하고 폴더 목록 받기', 'Save and fetch folder list', '保存してフォルダ一覧を取得', '保存并获取文件夹列表'],
    ['목록을 아직 받지 않았습니다.', 'The list has not been fetched yet.', 'まだ一覧を取得していません。', '尚未获取列表。'],
    ['구글 캘린더 ID (쉼표로 여러 개, 비우면 연결 안 함)', 'Google Calendar IDs (comma-separated; empty = none)', 'GoogleカレンダーID(カンマ区切り、空欄で接続なし)', 'Google 日历 ID（逗号分隔，留空则不连接）'],
    ['예: family@gmail.com, xxxx@group.calendar.google.com', 'e.g. family@gmail.com, xxxx@group.calendar.google.com', '例: family@gmail.com, xxxx@group.calendar.google.com', '例：family@gmail.com, xxxx@group.calendar.google.com'],
    ['아직 기록이 없어요.', 'No records yet.', 'まだ記録がありません。', '还没有记录。'],

    // Admin · tools
    ['[Immich · 구글 드라이브] 사진 다시 연결', '[Immich · Google Drive] Relink photos', '[Immich・Googleドライブ] 写真を再接続', '[Immich · Google 云端硬盘] 重新关联照片'],
    ['[Immich] 장소 이름 새로 받기', '[Immich] Refresh place names', '[Immich] 場所名を再取得', '[Immich] 重新获取地名'],
    ['[Immich] 동영상 종류 바로잡기', '[Immich] Fix video types', '[Immich] 動画の種類を修正', '[Immich] 修正视频类型'],
    ['확인하고 다시 연결', 'Check and relink', '確認して再接続', '检查并重新关联'],
    ['주소 새로 받기', 'Refresh addresses', '住所を再取得', '重新获取地址'],
    ['바로잡기', 'Fix', '修正', '修正'],
    ['저장해 둔 사진 주소를 모두 지우고 새로 받을까요?', 'Clear all saved photo addresses and fetch them again?', '保存済みの写真の住所をすべて削除して再取得しますか?', '要清除所有已保存的照片地址并重新获取吗？'],

    // Admin · connections
    ['Immich (사진 서버)', 'Immich (photo server)', 'Immich(写真サーバー)', 'Immich（照片服务器）'],
    ['Immich 연결 사용', 'Use Immich', 'Immich接続を使用', '使用 Immich 连接'],
    ['Immich 주소', 'Immich URL', 'ImmichのURL', 'Immich 地址'],
    ['API 키', 'API key', 'APIキー', 'API 密钥'],
    ['구글 (캘린더 · 드라이브)', 'Google (Calendar · Drive)', 'Google(カレンダー・ドライブ)', 'Google（日历 · 云端硬盘）'],
    ['서비스 계정 키 파일 (JSON)', 'Service account key file (JSON)', 'サービスアカウントのキーファイル(JSON)', '服务账号密钥文件（JSON）'],
    ['키 파일 바꾸기 (JSON)', 'Replace key file (JSON)', 'キーファイルを変更(JSON)', '更换密钥文件（JSON）'],
    ['키 지우기', 'Remove key', 'キーを削除', '删除密钥'],
    ['키 파일을 골라 주세요.', 'Choose a key file.', 'キーファイルを選択してください。', '请选择密钥文件。'],
    ['키 파일이 너무 커요. 서비스 계정 JSON 키가 맞는지 확인해 주세요.', 'The key file is too large. Check that it is a service account JSON key.', 'キーファイルが大きすぎます。サービスアカウントのJSONキーか確認してください。', '密钥文件过大，请确认是否为服务账号 JSON 密钥。'],
    ['구글 키를 삭제하시겠습니까? 모든 일기장의 구글 캘린더와 드라이브 사진이 표시되지 않습니다.', 'Remove the Google key? Google Calendar and Drive photos will no longer appear in any diary.', 'Googleキーを削除しますか? すべての日記帳でGoogleカレンダー・ドライブの写真が表示されなくなります。', '要删除 Google 密钥吗？所有日记本中的 Google 日历和云端硬盘照片将不再显示。'],
    ['사진 정보 공개 (핵심 가족이 아닌 사람에게)', 'Photo info visibility (for non-core members)', '写真情報の公開(コアファミリー以外)', '照片信息公开（非核心家庭成员）'],
    ['대략만 (약 1km, 소수점 2자리)', 'Approximate (about 1 km, 2 decimals)', 'おおよそ(約1km、小数点以下2桁)', '大致（约 1 公里，保留两位小数）'],
    ['안 보임 (주소·지도·장소 검색 모두)', 'Hidden (address, map, place search)', '非表示(住所・地図・場所検索すべて)', '隐藏（地址、地图、地点搜索）'],
    ['정확하게', 'Exact', '正確に', '精确'],
    ['안 보임 (인물 검색도 막음)', 'Hidden (people search also blocked)', '非表示(人物検索も不可)', '隐藏（同时禁用人物搜索）'],
    ['보임 (사진 속 인물 이름·나이)', 'Shown (names and ages)', '表示(写真の人物の名前・年齢)', '显示（照片中人物的姓名和年龄）'],

    // My diaries
    ['이 일기장 설정', 'Diary settings', 'この日記帳の設定', '此日记本设置'],
    ['주요 설정', 'General', '主な設定', '主要设置'],
    ['라벨 및 일정 설정', 'Labels & events', 'ラベルと予定の設定', '标签和日程设置'],
    ['옵션 설정', 'Options', 'オプション設定', '选项设置'],
    ['일기장 이름 (%d 검색에 쓰여요, 겹치면 안 돼요)', 'Diary name (used in %d search; must be unique)', '日記帳名(%d 検索に使用、重複不可)', '日记本名称（用于 %d 搜索，不可重复）'],
    ['%d 검색과 일기장 목록에 쓰여요. 다른 일기장과 겹치면 안 돼요.', 'Used in %d search and the diary list. Must be unique.', '%d 検索と日記帳一覧に使われます。他の日記帳と重複できません。', '用于 %d 搜索和日记本列表，不可与其他日记本重复。'],
    ['머리글 작은 제목', 'Header subtitle', 'ヘッダーの小見出し', '页眉小标题'],
    ['머리글 큰 제목', 'Header title', 'ヘッダーの大見出し', '页眉大标题'],
    ['예: FAMILY JOURNAL (비우면 안 보임)', 'e.g. FAMILY JOURNAL (empty = hidden)', '例: FAMILY JOURNAL(空欄で非表示)', '例：FAMILY JOURNAL（留空则不显示）'],
    ['예: 우리 가족의 기록 (비우면 일기장 이름)', 'e.g. Our Family Journal (empty = diary name)', '例: 家族の記録(空欄で日記帳名)', '例：我们的家庭日记（留空则用日记本名称）'],
    ['D+ 기준일 (비우면 D+ 표시 안 함)', 'D+ base date (empty = no D+)', 'D+ 基準日(空欄で非表示)', 'D+ 基准日（留空则不显示）'],
    ['공개 그룹', 'Visible to groups', '公開グループ', '公开群组'],
    ['기본 공개', 'Default', '既定で公開', '默认公开'],
    ['사람 아이콘: 그룹 색 · 함께 쓰기: 서로 쓰고 고치기 · 기본 공개: 새 일기에 처음부터 켜지는 칩', 'Person icon: group color · Co-write: write and edit together · Default: chips on for new entries', '人アイコン: グループの色 · 共同作成: 互いに書いて編集 · 既定で公開: 新しい日記で最初からオンになるチップ', '人物图标：群组颜色 · 共同写作：互相写作和编辑 · 默认公开：新日记默认开启'],
    ['연결된 그룹이 없어요 — 나만 보는 일기장이에요.', 'No groups linked — this diary is visible only to you.', '接続されたグループがありません — 自分だけの日記帳です。', '没有连接的群组 — 这是仅自己可见的日记本。'],
    ['사진·동영상 붙이기', 'Attach photos and videos', '写真・動画を添付', '附加照片和视频'],
    ['사진 출처: Immich', 'Photo source: Immich', '写真のソース: Immich', '照片来源：Immich'],
    ['기본 인물 (Immich 인물 이름)', 'Default person (Immich name)', '既定の人物(Immichの人物名)', '默认人物（Immich 人物名）'],
    ['기본 인물 없음 (모든 사진)', 'No default person (all photos)', '既定の人物なし(すべての写真)', '无默认人物（全部照片）'],
    ['예: 아이 이름 (비우면 모든 사진)', 'e.g. Child\'s name (empty = all photos)', '例: 子どもの名前(空欄ですべての写真)', '例：孩子的名字（留空则全部照片）'],
    ['사진 고르기와 자동 일기에서 이 사람 사진을 먼저 보여 줘요. 비우면 그날 사진 모두.', 'Photos of this person are shown first in the photo picker and auto diary. Empty = all photos of the day.', '写真の選択と自動日記で、この人物の写真を先に表示します。空欄ではその日の写真すべて。', '在选择照片和自动日记中优先显示此人的照片。留空则显示当天全部照片。'],
    ['일기 태그를 Immich 사진에도 붙이기 (회사·개인 일기장은 끄는 것을 권해요)', 'Also add entry tags to Immich photos (recommended off for work/personal diaries)', '日記のタグをImmichの写真にも付ける(会社・個人の日記帳はオフを推奨)', '将日记标签也添加到 Immich 照片（工作/个人日记本建议关闭）'],
    ['라벨', 'Labels', 'ラベル', '标签'],
    ['+ 라벨 추가', '+ Add label', '+ ラベルを追加', '+ 添加标签'],
    ['라벨 이름 (12자까지)', 'Label name (up to 12)', 'ラベル名(12文字まで)', '标签名称（最多 12 字）'],
    ['라벨은 12개까지예요.', 'Up to 12 labels.', 'ラベルは12個までです。', '最多 12 个标签。'],
    ['라벨이 없습니다. 타임라인에는 회색 점(일상)으로 표시됩니다.', 'No labels. Entries appear with a gray dot (daily) on the timeline.', 'ラベルがありません。タイムラインには灰色の点(日常)で表示されます。', '没有标签，时间线中显示为灰点（日常）。'],
    ['라벨 이름을 바꾸면 새 라벨이 돼요. 예전 일기 라벨은 같은 이름으로 다시 만들면 다시 보여요.', 'Renaming a label creates a new label. Old entries show the label again if you recreate it with the same name.', 'ラベル名を変更すると新しいラベルになります。以前の日記のラベルは同じ名前で作り直すと再び表示されます。', '更改标签名称会创建新标签。以相同名称重新创建后，旧日记的标签会再次显示。'],
    ['가져올 일정 (구글 캘린더)', 'Events to import (Google Calendar)', '取り込む予定(Googleカレンダー)', '要导入的日程（Google 日历）'],
    ['제목이 라벨로 시작하는 일정만 (예: Trip/ 여수)', 'Only events whose title starts with a label (e.g. Trip/ Yeosu)', 'タイトルがラベルで始まる予定のみ(例: Trip/ 麗水)', '仅标题以标签开头的日程（例：Trip/ 丽水）'],
    ['제목 어디든 라벨이 들어간 일정 (예: 여수 여행)', 'Events with a label anywhere in the title (e.g. Yeosu Trip)', 'タイトルのどこかにラベルを含む予定(例: 麗水 Trip)', '标题中任意位置含标签的日程（例：丽水 Trip）'],
    ['모든 일정 (라벨 없는 일정은 회색)', 'All events (unlabeled ones in gray)', 'すべての予定(ラベルのない予定は灰色)', '全部日程（无标签的显示为灰色）'],
    ['"모든 일정"은 개인 일정도 함께 쓰는 사람에게 보여요. 일기 전용 캘린더일 때 권해요.', '"All events" shows personal events to co-writers too. Recommended only for a diary-only calendar.', '「すべての予定」では個人の予定も共同作成者に表示されます。日記専用カレンダーの場合に推奨します。', '“全部日程”会向共同写作者显示个人日程，建议仅用于日记专用日历。'],
    ['육아 앱 일기 가져오기', 'Import from parenting app', '育児アプリの日記を取り込む', '导入育儿应用日记'],
    ['베이비타임', 'BabyTime', 'BabyTime', 'BabyTime'],
    ['키즈노트 (준비 중)', 'Kidsnote (coming soon)', 'キッズノート(準備中)', 'Kidsnote（准备中）'],
    ['키즈노트는 내보낸 파일 형식을 확인한 뒤 연결할게요.', 'Kidsnote will be supported after its export format is confirmed.', 'キッズノートはエクスポート形式を確認した後に対応します。', 'Kidsnote 将在确认导出格式后支持。'],
    ['내보낸 폴더', 'Export folder', 'エクスポートフォルダ', '导出文件夹'],
    ['내보낸 폴더 링크 (비우면 연결된 폴더 전체)', 'Export folder link (empty = entire linked folder)', 'エクスポートフォルダのリンク(空欄で接続フォルダ全体)', '导出文件夹链接（留空则为整个已连接文件夹）'],
    ['이미 글이 있는 날도 가져온 글로 바꾸기', 'Replace text on days that already have entries', 'すでに本文がある日も取り込んだ本文に置き換える', '已有内容的日期也替换为导入内容'],
    ['일기 로그인 비밀번호', 'Diary login password', '日記のログインパスワード', '日记登录密码'],
    ['미리 보기', 'Preview', 'プレビュー', '预览'],
    ['가져오기', 'Import', '取り込み', '导入'],
    ['가져오기는 일기 로그인 비밀번호를 넣어야 해요.', 'Enter your diary login password to import.', '取り込みには日記のログインパスワードが必要です。', '导入需要输入日记登录密码。'],
    ['가져올 일기를 찾지 못했어요. 폴더 안에 내보낸 TXT(…_desc.txt)가 있는지 확인해 주세요.', 'No entries to import were found. Check that the folder contains the exported TXT (…_desc.txt).', '取り込む日記が見つかりません。フォルダ内にエクスポートしたTXT(…_desc.txt)があるか確認してください。', '未找到要导入的日记，请确认文件夹中有导出的 TXT（…_desc.txt）。'],
    ['아직 내가 주인인 일기장이 없어요. 여기서 새로 만들 수 있어요.', 'You do not own any diaries yet. You can create one here.', 'まだ自分がオーナーの日記帳がありません。ここで作成できます。', '你还没有自己拥有的日记本，可以在这里新建。'],
    ['함께 쓰는 일기장 (주인만 설정을 바꿀 수 있어요)', 'Shared diaries (only the owner can change settings)', '共同の日記帳(設定はオーナーのみ変更可)', '共同日记本（仅所有者可更改设置）'],
    ['처음 설정을 가져올 일기장 (그룹·라벨·캘린더 — 만든 뒤 고칠 수 있어요)', 'Copy initial settings from (groups, labels, calendar — editable later)', '初期設定のコピー元(グループ・ラベル・カレンダー — 作成後に変更可)', '复制初始设置自（群组、标签、日历 — 创建后可修改）'],
    ['공유할 주소를 복사했어요.', 'Address copied.', '共有するアドレスをコピーしました。', '已复制共享地址。'],
    ['복사하지 못했어요. 주소를 길게 눌러 복사해 주세요.', 'Could not copy. Long-press the address to copy it.', 'コピーできませんでした。アドレスを長押ししてコピーしてください。', '复制失败，请长按地址复制。'],
    ['서비스 계정 이메일', 'Service account email', 'サービスアカウントのメール', '服务账号邮箱'],
    ['저장했어요. 가족 화면은 새로고침하면 바뀌어요.', 'Saved. Family members will see it after refreshing.', '保存しました。家族の画面は更新すると反映されます。', '已保存。家人刷新页面后即可看到。'],

    // Weekdays · time
    ['일요일', 'Sunday', '日曜日', '星期日'],
    ['월요일', 'Monday', '月曜日', '星期一'],
    ['화요일', 'Tuesday', '火曜日', '星期二'],
    ['수요일', 'Wednesday', '水曜日', '星期三'],
    ['목요일', 'Thursday', '木曜日', '星期四'],
    ['금요일', 'Friday', '金曜日', '星期五'],
    ['토요일', 'Saturday', '土曜日', '星期六'],
    ['오전', 'AM', '午前', '上午'],
    ['오후', 'PM', '午後', '下午'],

    // Entry audience · photo picker hints
    ['일기장 기본값 (일기장 설정을 바꾸면 이 일기도 같이 바뀌어요)', 'Diary default (changes if the diary settings change)', '日記帳の既定(日記帳の設定を変えるとこの日記も変わります)', '日记本默认值（更改日记本设置时此日记也会随之变化）'],
    ['함께 쓰기', 'Co-write', '共同作成', '共同写作'],
    ['자동 보충 한도에 도달했습니다. 추가 사진 불러오기를 이용해 주세요.', 'The auto-fill limit was reached. Use Load more photos.', '自動補充の上限に達しました。「追加の写真を読み込む」をご利用ください。', '已达到自动补充上限，请使用“加载更多照片”。'],
    ['(구글 드라이브 동영상은 원본이 그대로 오가서 짧은 것만 붙여요. 방금 올려 길이를 아직 모르는 것도 잠시 빠져요)', '(Google Drive videos are transferred as originals, so only short ones can be attached. Videos just uploaded whose length is not yet known are temporarily excluded.)', '(Googleドライブの動画は元のファイルがそのまま転送されるため、短いものだけ添付できます。アップロード直後で長さが不明なものも一時的に除外されます)', '（Google 云端硬盘视频按原文件传输，只能附加短视频。刚上传、时长未知的视频也会暂时排除）'],
    ['사진 출처: Immich — 지금 Immich 가 연결되어 있지 않아 사진을 고를 수 없어요. 관리자에게 Immich 연결이나 구글 드라이브 폴더 연결을 부탁하세요.', 'Photo source: Immich — Immich is not connected, so photos cannot be selected. Ask the administrator to connect Immich or a Google Drive folder.', '写真のソース: Immich — 現在Immichが接続されていないため写真を選択できません。管理者にImmichまたはGoogleドライブのフォルダの接続を依頼してください。', '照片来源：Immich — 当前未连接 Immich，无法选择照片。请联系管理员连接 Immich 或 Google 云端硬盘文件夹。'],
    ['사진 출처: 없음 — 글만 쓰는 일기장이에요. 사진을 붙이려면 관리자에게 Immich나 구글 드라이브 폴더 연결을 부탁하세요.', 'Photo source: none — this is a text-only diary. To attach photos, ask the administrator to connect Immich or a Google Drive folder.', '写真のソース: なし — テキストのみの日記帳です。写真を添付するには、管理者にImmichまたはGoogleドライブのフォルダの接続を依頼してください。', '照片来源：无 — 这是仅文字的日记本。如需附加照片，请联系管理员连接 Immich 或 Google 云端硬盘文件夹。'],
    ['캘린더·폴더를 연결하려면 아래 주소에 공유(캘린더는 "모든 일정 세부정보 보기", 폴더는 "뷰어")한 뒤, 캘린더 ID나 폴더 링크를 관리자에게 알려 주세요.', 'To connect a calendar or folder, share it with the address below (calendar: "See all event details", folder: "Viewer"), then send the calendar ID or folder link to the administrator.', 'カレンダー・フォルダを接続するには、下のアドレスに共有(カレンダーは「予定の詳細をすべて表示」、フォルダは「閲覧者」)した後、カレンダーIDまたはフォルダのリンクを管理者に伝えてください。', '要连接日历或文件夹，请先共享给下方地址（日历选“查看所有活动详情”，文件夹选“查看者”），再把日历 ID 或文件夹链接告诉管理员。'],
    ['구글 캘린더:', 'Google Calendar:', 'Googleカレンダー:', 'Google 日历：'],
    ['구글 드라이브:', 'Google Drive:', 'Googleドライブ:', 'Google 云端硬盘：'],
    ['구글 드라이브', 'Google Drive', 'Googleドライブ', 'Google 云端硬盘'],
    ['Immich (연결 안 됨)', 'Immich (not connected)', 'Immich(未接続)', 'Immich（未连接）'],
    ['Immich → 계정 설정 → API 키', 'Immich → Account Settings → API Keys', 'Immich → アカウント設定 → APIキー', 'Immich → 账户设置 → API 密钥'],

    // Admin · tool descriptions (per sentence)
    ['일기에 붙은 사진마다 번호와 함께 파일 지문(원본 내용으로 만든 값)을 저장합니다.', 'For each photo in an entry, its ID and a file fingerprint (a value computed from the original) are stored.', '日記に付いた写真ごとに、番号とファイルの指紋(元の内容から作った値)を保存しています。', '日记中的每张照片都会保存编号和文件指纹（根据原文件内容计算的值）。'],
    ['실행하면 모든 일기 사진을 확인하여 지문이 없는 사진에는 지문을 저장하고, 번호가 바뀐 사진은 지문이 같은 파일을 찾아 새 번호로 변경합니다.', 'Pressing this checks every photo in entries, stores fingerprints for photos without one, and relinks photos whose ID changed by finding the file with the same fingerprint.', '押すと日記のすべての写真を確認し、指紋のない写真には指紋を保存し、番号が変わった写真は指紋が同じファイルを探して新しい番号に置き換えます。', '点击后会检查所有日记照片：为没有指纹的照片保存指纹，编号变化的照片则查找指纹相同的文件并更新为新编号。'],
    ['Immich: 폴더 이동, 외부 라이브러리 재가져오기, Immich 재설치 후 실행합니다.', 'Immich: after moving folders, re-importing an external library, or reinstalling Immich.', 'Immich: フォルダを移動した、外部ライブラリを再取り込みした、Immichを再インストールしたとき。', 'Immich：移动文件夹、重新导入外部图库或重新安装 Immich 后。'],
    ['구글 드라이브: 사진을 다른 폴더·계정으로 옮긴 후 실행합니다(새 폴더가 일기장에 연결되어 있어야 합니다).', 'Google Drive: after moving photos to another folder or account (the new folder must be linked to the diary).', 'Googleドライブ: 写真を別のフォルダ・別のアカウントに移動したとき(新しいフォルダが日記帳に接続されている必要があります)。', 'Google 云端硬盘：将照片移到其他文件夹或账户后（新文件夹需已连接到日记本）。'],
    ['개별 사진은 열 때 자동으로 복구되지만, 큰 변경 후에는 한 번 실행하십시오.', 'Single photos are fixed automatically when viewed, but press this once after large changes.', '1枚ずつは表示時に自動で修正されますが、大きな変更の後は一度押してください。', '单张照片查看时会自动修复，但大规模变更后请点击一次。'],
    ['사진이 많으면 수 분이 걸릴 수 있습니다.', 'This may take a few minutes if there are many photos.', '写真が多い場合は数分かかることがあります。', '照片较多时可能需要几分钟。'],
    ['타임라인 카드의 주소와 장소 검색(%l)은 한 번 받은 장소 이름을 재사용하므로, Immich에서 장소 이름을 변경해도(예: 영문 → 한글) 이전 이름이 유지됩니다.', 'Timeline card addresses and place search (%l) reuse place names fetched once, so old names remain even if they change in Immich (e.g. English → Korean).', 'タイムラインカードの住所と場所検索(%l)は一度取得した場所名を再利用するため、Immichで場所名を変えても(例: 英語 → 韓国語)以前の名前が残ります。', '时间线卡片的地址和地点搜索（%l）会重复使用已获取的地名，因此即使在 Immich 中更改地名（例如英文 → 韩文），旧名称仍会保留。'],
    ['실행하면 저장된 주소를 삭제하고, 다음 조회 시 Immich에서 새로 받습니다.', 'Pressing this clears saved addresses; they are fetched again from Immich next time.', '押すと保存済みの住所を削除し、次に表示するときImmichから再取得します。', '点击后会清除已保存的地址，下次查看时从 Immich 重新获取。'],
    ['사진과 일기는 변경되지 않습니다.', 'Photos and entries are not changed.', '写真・日記には影響しません。', '不会改动照片和日记。'],
    ['Immich의 동영상이 사진으로 잘못 기록되어 재생되지 않거나 길이가 잘못 표시될 때 실행합니다.', 'Use this when videos attached from Immich were recorded as photos and do not play or show the wrong length.', 'Immichから添付した動画が写真として記録され、再生できない・長さがおかしいときに押します。', '当从 Immich 附加的视频被误记为照片而无法播放或时长异常时使用。'],
    ['서버 시작 시에도 한 번 자동 실행됩니다.', 'It also runs once automatically when the server starts.', 'サーバー起動時にも一度自動で実行されます。', '服务器启动时也会自动运行一次。'],
    ['구글 드라이브 동영상은 드라이브가 제공하는 파일 종류를 그대로 사용하므로 해당되지 않습니다.', 'Not needed for Google Drive videos, which use the file type reported by Drive.', 'Googleドライブの動画はドライブが返すファイル種類をそのまま使うため対象外です。', 'Google 云端硬盘视频直接使用云端硬盘提供的文件类型，无需此操作。'],
    ['(서버를 켤 때 한 지문 저장 결과예요.', '(This is the result of fingerprinting at server start.', '(サーバー起動時の指紋保存の結果です。', '（这是服务器启动时保存指纹的结果。'],
    ['Immich가 연결되어 있지 않아 Immich 전용 도구([Immich] 장소 이름 새로 받기, 동영상 종류 바로잡기)는 표시하지 않습니다.', 'Immich is not connected, so Immich-only tools (Refresh place names, Fix video types) are hidden.', 'Immichが接続されていないため、Immich専用ツール(場所名の再取得・動画の種類の修正)は非表示にしています。', '未连接 Immich，因此隐藏了 Immich 专用工具（重新获取地名、修正视频类型）。'],
    ['사진 다시 연결은 구글 드라이브 사진만 확인합니다.', 'Relink photos checks Google Drive photos only.', '写真の再接続はGoogleドライブの写真のみ確認します。', '重新关联照片仅检查 Google 云端硬盘照片。'],

    // Admin · connection descriptions
    ['API 키는 저장 후 다시 표시되지 않습니다(끝 4자리만 표시).', 'Once saved, the API key is not shown again (only the last 4 characters).', 'APIキーは保存後は再表示されません(末尾4文字のみ)。', 'API 密钥保存后不再显示（仅显示末尾 4 位）。'],
    ['키는 Immich에서 이 서비스 전용으로 발급하십시오.', 'Create a dedicated key for this diary in Immich.', 'キーはImmichでこの日記専用に作成してください。', '请在 Immich 中为此日记单独创建密钥。'],
    ['Immich를 사용하면 사진 선택, 인물·장소·스마트 검색, 자동 일기에 Immich 사진을 사용합니다.', 'With Immich, photo selection, people/place/smart search and auto diary use Immich photos.', 'Immichがあれば、写真の選択・人物/場所/スマート検索・自動日記にImmichの写真を使います。', '有 Immich 时，选择照片、人物/地点/智能搜索和自动日记都会使用 Immich 照片。'],
    ['사용하지 않으면 연결을 끄고, 일기장별로 구글 드라이브 폴더를 사진 출처로 지정하십시오.', 'Without it, leave this off and use a Google Drive folder as each diary\'s photo source.', 'ない場合はオフにして、日記帳ごとにGoogleドライブのフォルダを写真のソースとして使えます。', '没有时请保持关闭，并为每个日记本使用 Google 云端硬盘文件夹作为照片来源。'],
    ['Immich 연결이 비활성화되어 있습니다.', 'Immich connection is disabled.', 'Immich接続はオフになっています。', 'Immich 连接已关闭。'],
    ['쓰려면 서버 주인이 도커 설정에 IMMICH_ALLOWED 를 넣고 다시 켜야 해요 ("true": 집 안 Immich 도, "public": 인터넷 https 주소만).', 'To use it, the server owner must set IMMICH_ALLOWED in the Docker settings and restart ("true": home-network Immich too, "public": internet https addresses only).', '使用するには、サーバーの管理者がDocker設定にIMMICH_ALLOWEDを追加して再起動する必要があります("true": 宅内のImmichも可、"public": インターネットのhttpsアドレスのみ)。', '如需使用，服务器所有者需在 Docker 设置中添加 IMMICH_ALLOWED 并重启（"true"：也允许家庭网络的 Immich；"public"：仅限互联网 https 地址）。'],
    ['그 전에는 일기장별로 구글 드라이브 폴더 또는 "사진 없음"을 사용하십시오.', 'Until then, use a Google Drive folder or "No photos" for each diary.', 'それまでは日記帳ごとにGoogleドライブのフォルダまたは「写真なし」を使います。', '在此之前，请为每个日记本使用 Google 云端硬盘文件夹或“无照片”。'],
    ['이 서버에서는 인터넷에서 열리는 https 주소의 Immich 만 연결할 수 있어요 (집 안 주소·http 는 안 돼요).', 'This server can connect only to Immich at an https address reachable from the internet (no home-network addresses or http).', 'このサーバーでは、インターネットから開けるhttpsアドレスのImmichのみ接続できます(宅内アドレス・httpは不可)。', '此服务器只能连接可从互联网访问的 https 地址的 Immich（不支持家庭网络地址或 http）。'],
    ['인증서도 유효해야 합니다(자체 서명 인증서 불가).', 'The certificate must also be valid (no self-signed certificates).', '証明書も正常である必要があります(自己署名証明書は不可)。', '证书也必须有效（不支持自签名证书）。'],
    ['구글 클라우드 콘솔에서 프로젝트를 만들고 Google Calendar API와 Google Drive API를 사용 설정한 뒤, 서비스 계정 → 키 → JSON으로 발급한 파일을 업로드하십시오.', 'Create a project in Google Cloud Console, enable the Google Calendar API and Google Drive API, then upload the file from Service account → Keys → JSON.', 'Google Cloud Consoleでプロジェクトを作成し、Google Calendar API・Google Drive APIを有効にした後、サービスアカウント → キー → JSONで取得したファイルをアップロードしてください。', '在 Google Cloud Console 中创建项目，启用 Google Calendar API 和 Google Drive API，然后上传通过“服务账号 → 密钥 → JSON”获取的文件。'],
    ['키 파일은 서버만 읽을 수 있도록 저장되며 다시 표시되지 않습니다.', 'The key file is stored so only the server can read it, and is not shown again.', 'キーファイルはサーバーのみが読めるように保存され、再表示されません。', '密钥文件仅服务器可读，保存后不再显示。'],
    ['업로드 후 컴퓨터에 있는 키 파일은 삭제해도 됩니다.', 'You can delete the key file on your computer after uploading.', 'アップロード後は、お使いのコンピュータのキーファイルを削除して構いません。', '上传后可以删除电脑上的密钥文件。'],
    ['로그인 비밀값은 서버가 처음 시작될 때 자동 생성되어 /app/data 에 저장됩니다(DB 백업에 함께 포함됩니다).', 'The login secret is generated automatically on first start and stored in /app/data (included in DB backups).', 'ログイン用の秘密値はサーバーの初回起動時に自動生成され、/app/data に保存されます(DBバックアップに含まれます)。', '登录密钥在服务器首次启动时自动生成并保存在 /app/data（包含在数据库备份中）。'],
    ['삭제하면 새로 생성되며 모든 기기에서 한 번 다시 로그인해야 합니다.', 'If deleted, a new one is created and all devices must sign in again once.', '削除すると新しく作成され、すべての端末で一度再ログインが必要になります。', '删除后会重新生成，所有设备需要重新登录一次。'],
    ['핵심 가족이 아닌 사람이 사진 정보(ⓘ)를 볼 때 얼마나 보여 줄지 정해요.', 'Sets how much photo info (ⓘ) is shown to people who are not core family.', 'コアファミリー以外の人が写真情報(ⓘ)を見るとき、どこまで表示するかを設定します。', '设置非核心家庭成员查看照片信息（ⓘ）时显示多少内容。'],
    ['핵심 가족, 그리고 관리 → 그룹에서 "사진 위치·인물 다 보기"를 켠 그룹(예: 조부모)은 늘 다 봐요.', 'Core family and groups with "Full photo location & people" enabled under Admin → Groups (e.g. grandparents) always see everything.', 'コアファミリー、および管理 → グループで「写真の位置・人物をすべて表示」をオンにしたグループ(例: 祖父母)は常にすべて表示されます。', '核心家庭成员，以及在“管理 → 群组”中开启“完整显示照片位置和人物”的群组（例如祖父母）始终可以看到全部内容。'],
    ['사진 원본의 위치가 드러나면 집·어린이집 위치를 알 수 있어요.', 'Exact photo locations can reveal where you live or where your child goes to daycare.', '写真の元の位置が分かると、自宅や保育園の場所が分かってしまいます。', '照片的原始位置可能暴露住址或幼儿园位置。'],
    ['이 일기장의 함께 쓰기 사용자에게만 해당 캘린더의 일정(일기장 라벨로 시작하는 일정)이 표시됩니다.', 'Only co-writers of this diary see events from this calendar (those starting with a diary label).', 'この日記帳の共同作成者にだけ、このカレンダーの予定(日記帳のラベルで始まるもの)が表示されます。', '只有此日记本的共同写作者能看到该日历的日程（以日记本标签开头的）。'],
    ['남의 캘린더를 넣지 않도록, 캘린더 주인에게 받은 ID만 넣어 주세요.', 'To avoid adding someone else\'s calendar, enter only IDs you received from the calendar owner.', '他人のカレンダーを追加しないよう、カレンダーの所有者から受け取ったIDのみ入力してください。', '为避免添加他人的日历，请只输入从日历所有者处获得的 ID。'],
    ['하위 폴더까지 읽어요.', 'Subfolders are included.', 'サブフォルダも読み込みます。', '也会读取子文件夹。'],
  ];

  /* Patterns: phrases mixing numbers/names */
  const WD = {'일': 0, '월': 1, '화': 2, '수': 3, '목': 4, '금': 5, '토': 6};
  const WDN = {en: ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'], ja: ['日', '月', '火', '水', '木', '金', '土'], zh: ['日', '一', '二', '三', '四', '五', '六']};
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const MONF = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const P = [
    [/^(\d{4})년 (\d{1,2})월 (\d{1,2})일$/, {en: m => `${MON[m[2] - 1]} ${+m[3]}, ${m[1]}`, ja: '$1年$2月$3日', zh: '$1年$2月$3日'}],
    [/^(\d{4})년 (\d{1,2})월$/, {en: m => `${MONF[m[2] - 1]} ${m[1]}`, ja: '$1年$2月', zh: '$1年$2月'}],
    [/^(\d{4})년 (\d{1,2})월 ▾$/, {en: m => `${MONF[m[2] - 1]} ${m[1]} ▾`, ja: '$1年$2月 ▾', zh: '$1年$2月 ▾'}],
    [/^(\d{4})년 ▾$/, {en: '$1 ▾', ja: '$1年 ▾', zh: '$1年 ▾'}],
    [/^(\d{4})년$/, {en: '$1', ja: '$1年', zh: '$1年'}],
    [/^(\d{1,2})월 (\d{1,2})일 \(([일월화수목금토])\)$/, {en: m => `${MON[m[1] - 1]} ${+m[2]} (${WDN.en[WD[m[3]]]})`, ja: m => `${+m[1]}月${+m[2]}日 (${WDN.ja[WD[m[3]]]})`, zh: m => `${+m[1]}月${+m[2]}日（周${WDN.zh[WD[m[3]]]}）`}],
    [/^(\d{4})년 (\d{1,2})월 (\d{1,2})일 \(([일월화수목금토])\)$/, {en: m => `${WDN.en[WD[m[4]]]}, ${MON[m[2] - 1]} ${+m[3]}, ${m[1]}`, ja: m => `${m[1]}年${+m[2]}月${+m[3]}日 (${WDN.ja[WD[m[4]]]})`, zh: m => `${m[1]}年${+m[2]}月${+m[3]}日（周${WDN.zh[WD[m[4]]]}）`}],
    [/^(오전|오후) (\d{1,2}):(\d{2})$/, {en: m => `${m[2]}:${m[3]} ${m[1] === '오전' ? 'AM' : 'PM'}`, ja: m => `${m[1] === '오전' ? '午前' : '午後'} ${m[2]}:${m[3]}`, zh: m => `${m[1] === '오전' ? '上午' : '下午'} ${m[2]}:${m[3]}`}],
    [/^같은 날 (\d+)\/(\d+)$/, {en: 'Same day $1/$2', ja: '同じ日 $1/$2', zh: '同一天 $1/$2'}],
    [/^키 ([\d.]+)(cm)?$/, {en: 'Height $1$2', ja: '身長 $1$2', zh: '身高 $1$2'}],
    [/^몸무게 ([\d.]+)(kg)?$/, {en: 'Weight $1$2', ja: '体重 $1$2', zh: '体重 $1$2'}],
    [/^머리둘레 ([\d.]+)(cm)?$/, {en: 'Head $1$2', ja: '頭囲 $1$2', zh: '头围 $1$2'}],
    [/^(\d+)일$/, {en: m => +m[1] === 1 ? '1 day' : `${m[1]} days`, ja: '$1日', zh: '$1天'}],
    [/^연결됨 (.+)$/, {en: 'Connected $1', ja: '接続済み $1', zh: '已连接 $1'}],
    [/^(.+) 공개$/, {en: 'Visible to $1', ja: '$1 に公開', zh: '对 $1 公开'}],
    [/^(.+) 뺌$/, {en: '$1 excluded', ja: '$1 を除外', zh: '已排除 $1'}],
    [/^(.+) 아이콘 색 바꾸기$/, {en: 'Change icon color for $1', ja: '$1 のアイコンの色を変更', zh: '更改 $1 的图标颜色'}],
    [/^(.+) 설정$/, {en: '$1 settings', ja: '$1 の設定', zh: '$1 设置'}],
    [/^(\d+)초$/, {en: '$1s', ja: '$1秒', zh: '$1秒'}],
    [/^(\d+)분$/, {en: '$1 min', ja: '$1分', zh: '$1分钟'}],
    [/^(\d+)(초|분)이 넘는 동영상 (\d+)개는 목록에서 뺐어요\.$/, {en: m => `${m[3]} videos longer than ${m[1]}${m[2] === '초' ? 's' : ' min'} were left out.`, ja: m => `${m[1]}${m[2] === '초' ? '秒' : '分'}を超える動画 ${m[3]}件は一覧から除外しました。`, zh: m => `已从列表中排除 ${m[3]} 个超过 ${m[1]}${m[2] === '초' ? '秒' : '分钟'} 的视频。`}],
    [/^폴더 소유자가 (\S+) 에 "뷰어"로 공유해야 읽을 수 있습니다\.$/, {en: 'The folder owner must share it with $1 as "Viewer".', ja: 'フォルダの所有者が $1 に「閲覧者」として共有する必要があります。', zh: '文件夹所有者需将其以“查看者”身份共享给 $1。'}],
    [/^캘린더 소유자가 (\S+) 에 공유한 캘린더만 읽을 수 있습니다\.$/, {en: 'Only calendars the owner has shared with $1 can be read.', ja: '所有者が $1 に共有したカレンダーのみ読み込めます。', zh: '只能读取所有者已共享给 $1 的日历。'}],
    [/^\(서버를 켤 때 한 지문 저장 결과예요\.$/, {en: '(This is the result of fingerprinting at server start.', ja: '(サーバー起動時の指紋保存の結果です。', zh: '（这是服务器启动时保存指纹的结果。'}],
    [/^(\d{4}-\d{2}-\d{2}) 하루$/, {en: '$1 (1 day)', ja: '$1 (1日)', zh: '$1（1天）'}],
    [/^(\d{4}-\d{2}-\d{2}) ~ (\d{4}-\d{2}-\d{2}) \((이전|이후) (\d+)일\)$/, {en: m => `${m[1]} ~ ${m[2]} (${m[4]} days ${m[3] === '이전' ? 'before' : 'after'})`, ja: m => `${m[1]} ~ ${m[2]} (${m[3] === '이전' ? '前' : '後'} ${m[4]}日)`, zh: m => `${m[1]} ~ ${m[2]}（${m[3] === '이전' ? '之前' : '之后'} ${m[4]}天）`}],
    [/^(\d+)개를 찾았습니다(?: \(동영상 (\d+)개\))?\. 탭해서 선택하세요\.$/, {en: m => `Found ${m[1]}${m[2] ? ` (${m[2]} videos)` : ''}. Tap to select.`, ja: m => `${m[1]}件見つかりました${m[2] ? ` (動画 ${m[2]}件)` : ''}。タップして選択してください。`, zh: m => `找到 ${m[1]} 个${m[2] ? `（视频 ${m[2]} 个）` : ''}。点按即可选择。`}],
    [/^인물 표시가 없는 동영상 (\d+)개도 함께 보여 드려요\.$/, {en: '$1 videos without people tags are also shown.', ja: '人物タグのない動画 $1件も表示します。', zh: '同时显示 $1 个未标记人物的视频。'}],
    [/^(\d{4})년 (\d{1,2})월 밀린 일기$/, {en: m => `Catch-up entries · ${MONF[m[2] - 1]} ${m[1]}`, ja: '$1年$2月の書きそびれ日記', zh: '$1年$2月 补写日记'}],
    [/^밀린 일기$/, {en: 'Catch-up entries', ja: '書きそびれ日記', zh: '补写日记'}],
    [/^([\d-]+)(?: ~ ([\d-]+))? 사이에서 고른 (\d+)편을 지워요\. 붙은 사진 연결·키\/몸무게도 함께 지워지고 되돌릴 수 없어요\. \(사진 원본은 Immich·드라이브에 그대로 있어요\)$/, {en: m => `Deletes ${m[3]} selected entries from ${m[1]}${m[2] ? ' to ' + m[2] : ''}. Photo links and measurements are deleted too, and this cannot be undone. (Original photos stay in Immich/Drive.)`, ja: m => `${m[1]}${m[2] ? ' ~ ' + m[2] : ''} の間で選んだ ${m[3]}件を削除します。添付写真の接続・身長/体重も削除され、元に戻せません。(写真の元ファイルはImmich・ドライブにそのまま残ります)`, zh: m => `将删除 ${m[1]}${m[2] ? ' ~ ' + m[2] : ''} 之间选中的 ${m[3]} 篇日记。关联的照片和身高/体重也会一并删除，且无法恢复。（原始照片仍保留在 Immich/云端硬盘中）`}],
    [/^\(내가 쓰지 않았거나 이미 없는 (\d+)편은 건너뛰었어요\)$/, {en: '($1 entries not written by you or already gone were skipped.)', ja: '(自分が書いていない、またはすでにない $1件はスキップしました)', zh: '（已跳过 $1 篇非本人撰写或已不存在的日记）'}],
    [/^일기 (\d+)편 · 한꺼번에 보기$/, {en: '$1 entries · view all together', ja: '日記 $1件 · まとめて表示', zh: '日记 $1篇 · 一起查看'}],
    [/^주인 ([^·]+)$/, {en: 'Owner $1', ja: 'オーナー $1', zh: '所有者 $1'}],
    [/^없음\(어드민 관리\)$/, {en: 'none (admin managed)', ja: 'なし(管理者が管理)', zh: '无（管理员管理）'}],
    [/^아이디 (\S+)$/, {en: 'Username $1', ja: 'ユーザー名 $1', zh: '用户名 $1'}],
    [/^로그인된 기기 (\d+)곳$/, {en: '$1 signed-in devices', ja: 'ログイン中の端末 $1台', zh: '已登录设备 $1 台'}],
    [/^사용 중지$/, {en: 'Deactivated', ja: '使用停止', zh: '已停用'}],
    [/^스마트 검색 "(.+)": (\d+)장 \(일기에 있는 사진 (\d+)장$/, {en: 'Smart search "$1": $2 photos ($3 in entries', ja: 'スマート検索「$1」: $2枚 (日記にある写真 $3枚', zh: '智能搜索“$1”：$2 张（日记中的照片 $3 张'}],
    [/^흐리게 보이는 사진은 일기에 없는 사진\)$/, {en: 'dimmed photos are not in any entry)', ja: '薄く表示される写真は日記にない写真)', zh: '变暗的照片不在日记中）'}],
    [/^스마트 검색 "(.+)": 찾은 사진이 없어요\.$/, {en: 'Smart search "$1": no photos found.', ja: 'スマート検索「$1」: 写真が見つかりません。', zh: '智能搜索“$1”：未找到照片。'}],
    [/^%s 는 다른 조건과 함께 쓸 수 없어서 %s 뒤의 말만 찾았어요\.$/, {en: '%s cannot be combined with other conditions, so only the words after %s were searched.', ja: '%s は他の条件と併用できないため、%s の後の語のみ検索しました。', zh: '%s 不能与其他条件同时使用，因此只搜索了 %s 后面的词。'}],
    [/^\|\| 검색은 (\d+)(편|장)만 보여드려요\. \(전체 (\d+)(편|장)\)$/, {en: '|| search shows only $1 results. (Total $3)', ja: m => `|| 検索は ${m[1]}${m[2] === '편' ? '件' : '枚'}のみ表示します。(全${m[3]}${m[4] === '편' ? '件' : '枚'})`, zh: m => `|| 搜索仅显示 ${m[1]} ${m[2] === '편' ? '篇' : '张'}。（共 ${m[3]} ${m[4] === '편' ? '篇' : '张'}）`}],
    [/^아직 안 되는 조건은 빼고 찾았어요: (.+)$/, {en: 'Searched without unsupported conditions: $1', ja: '未対応の条件を除いて検索しました: $1', zh: '已忽略暂不支持的条件进行搜索：$1'}],
    [/^썸네일을 불러오지 못한 사진 (\d+)장 제외$/, {en: '$1 photos without thumbnails excluded', ja: 'サムネイルを読み込めなかった写真 $1枚を除外', zh: '已排除 $1 张无法加载缩略图的照片'}],
    [/^현재 (\d+)장 표시$/, {en: 'showing $1', ja: '現在 $1枚表示', zh: '当前显示 $1 张'}],
    [/^누락된 썸네일을 보충했습니다\. 현재 (\d+)장 표시 중입니다\.$/, {en: 'Missing thumbnails were filled in. Showing $1.', ja: '欠けていたサムネイルを補充しました。現在 $1枚表示中です。', zh: '已补充缺失的缩略图，当前显示 $1 张。'}],
    [/^사진 (\d+)장을 확인했습니다\. 현재 (\d+)장 표시 중입니다\.$/, {en: 'Checked $1 photos. Showing $2.', ja: '写真 $1枚を確認しました。現在 $2枚表示中です。', zh: '已检查 $1 张照片，当前显示 $2 张。'}],
    [/^추가 사진을 불러오지 못했습니다: (.+)$/, {en: 'Could not load more photos: $1', ja: '追加の写真を読み込めませんでした: $1', zh: '无法加载更多照片：$1'}],
    [/^(.+) 일기를 삭제할까요\?$/, {en: 'Delete the entry for $1?', ja: '$1 の日記を削除しますか?', zh: '要删除 $1 的日记吗？'}],
    [/^외 (\d+)$/, {en: '+$1 more', ja: '他 $1件', zh: '等 $1 项'}],
    [/^(.+) 외 (\d+)$/, {en: '$1 +$2', ja: '$1 他$2件', zh: '$1 等$2项'}],
    [/^키\/몸무게 (\d+)개$/, {en: '$1 measurements', ja: '身長/体重 $1件', zh: '身高/体重 $1 条'}],
    [/^폴더에 없는 사진 (\d+)장$/, {en: '$1 photos not in folder', ja: 'フォルダにない写真 $1枚', zh: '文件夹中没有的照片 $1 张'}],
    [/^(\d+)초가 넘는 동영상 (\d+)개는 뺐어요$/, {en: '$2 videos over $1s left out', ja: '$1秒を超える動画 $2件は除外', zh: '已排除超过 $1 秒的视频 $2 个'}],
    [/^저장된 주소 (\d+)개를 지웠어요\. 가족이 타임라인을 열면 새 주소로 나와요\.$/, {en: 'Cleared $1 saved addresses. New addresses appear when the timeline is opened.', ja: '保存済みの住所 $1件を削除しました。タイムラインを開くと新しい住所が表示されます。', zh: '已清除 $1 个已保存地址。打开时间线时会显示新地址。'}],
    [/^서비스 계정: (\S+) — 캘린더와 폴더를 이 주소에 공유한 뒤, 관리 → 일기장에서 일기장별로 연결합니다\.$/, {en: 'Service account: $1 — once family members share calendars or folders with this address, link them per diary under Admin → Diaries.', ja: 'サービスアカウント: $1 — 家族がカレンダー・フォルダをこのアドレスに共有したら、管理 → 日記帳で日記帳ごとに接続します。', zh: '服务账号：$1 — 家人将日历或文件夹共享给此地址后，在“管理 → 日记本”中为每个日记本连接。'}],
    [/^'(.+)' 드라이브 폴더에서 (\d+)개를 받았어요\.$/, {en: "Fetched $2 items from Drive folder '$1'.", ja: 'ドライブフォルダ「$1」から $2件を取得しました。', zh: '已从云端硬盘文件夹“$1”获取 $2 个项目。'}],
    [/^'(.+)' 일기장을 삭제할까요\? \(일기가 없는 일기장만 지울 수 있어요\)$/, {en: "Delete the diary '$1'? (Only diaries without entries can be deleted.)", ja: '日記帳「$1」を削除しますか?(日記のない日記帳のみ削除できます)', zh: '要删除日记本“$1”吗？（只能删除没有日记的日记本）'}],
    [/^사진 출처: 구글 드라이브 폴더$/, {en: 'Photo source: Google Drive folder', ja: '写真のソース: Googleドライブのフォルダ', zh: '照片来源：Google 云端硬盘文件夹'}],
    [/^인물·스마트 검색 없음$/, {en: 'no people/smart search', ja: '人物・スマート検索なし', zh: '无人物/智能搜索'}],
    [/^(\d{1,2})월 (\d{1,2})일 (오전|오후) (\d{1,2}):(\d{2})$/, {en: m => `${MON[m[1] - 1]} ${+m[2]} ${m[4]}:${m[5]} ${m[3] === '오전' ? 'AM' : 'PM'}`, ja: m => `${+m[1]}月${+m[2]}日 ${m[3] === '오전' ? '午前' : '午後'} ${m[4]}:${m[5]}`, zh: m => `${+m[1]}月${+m[2]}日 ${m[3] === '오전' ? '上午' : '下午'} ${m[4]}:${m[5]}`}],
    [/^(\d{1,2})월 (\d{1,2})일$/, {en: m => `${MON[m[1] - 1]} ${+m[2]}`, ja: '$1月$2日', zh: '$1月$2日'}],
    [/^비슷한 사진 (\d+)장 \(일기에 있는 사진 (\d+)장$/, {en: '$1 similar photos ($2 in entries', ja: '似た写真 $1枚 (日記にある写真 $2枚', zh: '相似照片 $1 张（日记中的照片 $2 张'}],
    [/^비슷한 사진 (\d+)장$/, {en: '$1 similar', ja: '似た写真 $1枚', zh: '相似照片 $1张'}],
    [/^사용하지 않아 (\d+)초 뒤 자동으로 로그아웃됩니다\.$/, {en: 'Signing out in $1 seconds due to inactivity.', ja: '操作がないため $1秒後に自動的にログアウトします。', zh: '由于无操作，将在 $1 秒后自动退出登录。'}],
    [/^(\d+)편$/, {en: '$1 entries', ja: '$1件', zh: '$1篇'}],
    [/^(\d+)장$/, {en: '$1 photos', ja: '$1枚', zh: '$1张'}],
    [/^일기 (\d+)편$/, {en: '$1 entries', ja: '日記 $1件', zh: '日记 $1篇'}],
    [/^사진 (\d+)장$/, {en: '$1 photos', ja: '写真 $1枚', zh: '照片 $1张'}],
    [/^(\d+)편 선택$/, {en: '$1 selected', ja: '$1件選択', zh: '已选 $1 篇'}],
    [/^(\d+)편 더 보기$/, {en: 'Show $1 more', ja: 'さらに$1件', zh: '再显示 $1 篇'}],
    [/^(\d+)장 더 보기$/, {en: 'Show $1 more', ja: 'さらに$1枚', zh: '再显示 $1 张'}],
    [/^모두 (\d+)편$/, {en: '$1 in total', ja: '全$1件', zh: '共 $1 篇'}],
    [/^검색 (\d+)편$/, {en: '$1 results', ja: '検索 $1件', zh: '搜索 $1篇'}],
    [/^검색 (\d+)장$/, {en: '$1 results', ja: '検索 $1枚', zh: '搜索 $1张'}],
    [/^검색 결과 (\d+)편$/, {en: '$1 results', ja: '検索結果 $1件', zh: '搜索结果 $1篇'}],
    [/^검색 결과 (\d+)장$/, {en: '$1 results', ja: '検索結果 $1枚', zh: '搜索结果 $1张'}],
    [/^스마트 (\d+)장$/, {en: 'Smart $1', ja: 'スマート $1枚', zh: '智能 $1张'}],
    [/^(\d+)세$/, {en: 'age $1', ja: '$1歳', zh: '$1岁'}],
    [/^일기 (\d+)편 지우기$/, {en: 'Delete $1 entries', ja: '日記 $1件を削除', zh: '删除 $1 篇日记'}],
    [/^일기 (\d+)편을 지웠어요\.$/, {en: 'Deleted $1 entries.', ja: '日記 $1件を削除しました。', zh: '已删除 $1 篇日记。'}],
    [/^(\d{4})년까지 볼 수 있는 일기가 없어요\.$/, {en: 'No entries up to $1.', ja: '$1年までに閲覧できる日記がありません。', zh: '截至 $1 年没有可查看的日记。'}],
    [/^대략 ([\d.-]+), ([\d.-]+) \(약 1km 범위\)$/, {en: 'Approx. $1, $2 (about 1 km)', ja: 'おおよそ $1, $2 (約1km範囲)', zh: '大致 $1, $2（约 1 公里范围）'}],
    [/^기본 인물: (.+)$/, {en: 'Default person: $1', ja: '既定の人物: $1', zh: '默认人物：$1'}],
    [/^동영상 (\d+)개를 바로잡았어요\.$/, {en: 'Fixed $1 videos.', ja: '動画 $1件を修正しました。', zh: '已修正 $1 个视频。'}],
    [/^받아 둔 사진·동영상 (\d+)개$/, {en: '$1 photos/videos fetched', ja: '取得済みの写真・動画 $1件', zh: '已获取照片/视频 $1 个'}],
    [/^드라이브에서 사진·동영상 (\d+)개를 새로 받았어요\.$/, {en: 'Fetched $1 photos/videos from Drive.', ja: 'ドライブから写真・動画を$1件取得しました。', zh: '已从云端硬盘获取 $1 个照片/视频。'}],
    [/^'(.+)' 일기장을 삭제할까요\?$/, {en: "Delete the diary '$1'?", ja: "日記帳「$1」を削除しますか?", zh: '要删除日记本“$1”吗？'}],
    [/^'(.+)' 그룹을 삭제할까요\?$/, {en: "Delete the group '$1'?", ja: "グループ「$1」を削除しますか?", zh: '要删除群组“$1”吗？'}],
    [/^올렸어요 · (.+)$/, {en: 'Uploaded · $1', ja: 'アップロードしました · $1', zh: '已上传 · $1'}],
    [/^구글 로그인 됐어요 · (.+)$/, {en: 'Signed in to Google · $1', ja: 'Googleにログインしました · $1', zh: '已登录 Google · $1'}],
    [/^연결됐어요 · Immich (.+)$/, {en: 'Connected · Immich $1', ja: '接続しました · Immich $1', zh: '已连接 · Immich $1'}],
    [/^저장된 키 (.+) \(바꿀 때만 입력\)$/, {en: 'Saved key $1 (enter only to change)', ja: '保存済みのキー $1 (変更時のみ入力)', zh: '已保存密钥 $1（仅修改时输入）'}],
    [/^바꿨어요\. \(아이디: (.+)\)$/, {en: 'Changed. (Username: $1)', ja: '変更しました。(ユーザー名: $1)', zh: '已修改。（用户名：$1）'}],
  ];

  /* ---------------- Translation ---------------- */
  const IDX = {en: 1, ja: 2, zh: 3};
  const D = new Map();
  ROWS.forEach(r => D.set(r[0].trim(), r));
  function fill(rep, m){
    return typeof rep === 'function' ? rep(m) : rep.replace(/\$(\d)/g, (_, i) => m[+i] == null ? '' : m[+i]);
  }
  function core(s, depth){
    const r = D.get(s);
    if(r && r[IDX[lang]] != null) return r[IDX[lang]];
    for(const [re, reps] of P){
      const m = re.exec(s);
      if(m && reps[lang]) return fill(reps[lang], m);
    }
    if(depth < 2){
      // "Prefix: rest" — prefix and rest separately (e.g. "삭제 실패: server message")
      const ci = s.indexOf(': ');
      if(ci > 0){
        const head = D.get(s.slice(0, ci + 1));
        if(head && head[IDX[lang]] != null){
          const rest = s.slice(ci + 2);
          const hd = head[IDX[lang]];
          return hd + (/[：:]$/.test(hd) && hd.endsWith('：') ? '' : ' ') + (core(rest.trim(), depth + 1) ?? rest);
        }
      }
      // Multiple lines — per line
      if(s.includes('\n')){
        let changed = false;
        const out = s.split('\n').map(l => { const tl = l.trim(); if(!tl) return l; const t = core(tl, depth); if(t != null){ changed = true; return t; } return l; });
        if(changed) return out.join('\n');
      }
      // Multiple sentences — per sentence (long help texts are put in the dictionary sentence by sentence)
      if(/[.?!] \S/.test(s)){
        const parts = s.split(/(?<=[.?!]) +/);
        if(parts.length > 1){
          let changed = false;
          const out = parts.map(p => { const t = core(p, depth + 1); if(t != null){ changed = true; return t; } return p; });
          if(changed) return out.join(lang === 'en' ? ' ' : (out.every(x => /[。）)]$/.test(x)) ? '' : ' '));
        }
      }
      // "A · B · C" — per piece
      if(s.includes(' · ')){
        const parts = s.split(' · ');
        let changed = false;
        const out = parts.map(p => { const t = core(p.trim(), depth + 1); if(t != null){ changed = true; return t; } return p; });
        if(changed) return out.join(' · ');
      }
    }
    return null;
  }
  function t(str){
    if(lang === 'ko' || str == null) return str;
    const s = String(str);
    const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    if(!m[2] || !/[가-힣]/.test(m[2])) return s;
    const r = core(m[2], 0);
    return r == null ? s : m[1] + r + m[3];
  }

  /* ---------------- Apply to the page ---------------- */
  const ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];
  const SKIP = 'script,style,textarea,[data-noi18n],[contenteditable="true"]';   // Places where text is not replaced
  const NOWALK = 'script,style,[data-noi18n],[contenteditable="true"]';          // Places not entered at all (textarea only gets its placeholder replaced)
  function doText(n){
    const p = n.parentElement;
    if(!p || p.closest(SKIP)) return;
    const v = n.nodeValue;
    if(!v || !/[가-힣]/.test(v)) return;
    const r = t(v);
    if(r !== v) n.nodeValue = r;
  }
  function doEl(el){
    if(el.closest && el.closest('[data-noi18n]')) return;
    for(const a of ATTRS){
      const v = el.getAttribute && el.getAttribute(a);
      if(v && /[가-힣]/.test(v)){ const r = t(v); if(r !== v) el.setAttribute(a, r); }
    }
  }
  function apply(root){
    if(lang === 'ko' || !root) return;
    if(root.nodeType === 3){ doText(root); return; }
    if(root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
    if(root.nodeType === 1){ if(root.closest(NOWALK)) return; doEl(root); }
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode(n){
        if(n.nodeType === 1 && n.matches(NOWALK)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    let n;
    while((n = w.nextNode())){ if(n.nodeType === 3) doText(n); else doEl(n); }
  }
  let obs = null;
  function start(){
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : lang;
    if(lang === 'ko') return;
    document.title = t(document.title);
    apply(document.body);
    obs = new MutationObserver(ms => {
      for(const m of ms){
        if(m.type === 'childList') m.addedNodes.forEach(apply);
        else if(m.type === 'characterData') doText(m.target);
        else if(m.type === 'attributes') doEl(m.target);
      }
    });
    obs.observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS});
    // Text of alert/confirm dialogs too
    const A = window.alert.bind(window), C = window.confirm.bind(window), Pr = window.prompt.bind(window);
    window.alert = m => A(t(m));
    window.confirm = m => C(t(m));
    window.prompt = (m, d) => Pr(t(m), d);
  }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();

  window.I18N = {
    LANGS,
    get lang(){ return lang; },
    t,
    // Match the UI to the language saved in the account ('' = browser language). Redraw the UI if it changes.
    sync(saved){
      const want = LANGS.includes(saved) ? saved : browserLang();
      if(want !== lang){ location.reload(); }
    },
  };
})();
