# AI-thinking（Trellis）

<img src="static/img/trellis-logo.png" alt="Trellis logo" width="240">

> **テーマ**：AIを当たり前に使う時代に、学生が自分で考え、判断し、成長できる学びをデザインせよ

**答えを渡す前に、考える段階を渡すAI学習アプリ。**

AIに聞けば、考えなくてもすぐ答えが返ってくる。その結果、考えるより前にAIに答えを聞く癖がついてしまう——これが解決したい問題です。Trellisは、1問に対して段階的にヒントを与えて考えさせることで、この癖を徐々に無くしていきます。AIはすぐには答えず、詰まったら段階的にヒントを出し、理解できたかどうかは、自分の言葉で説明できるかで確認する。仕組みそのものを作ることで、「考える前にAIに頼る癖」をなくすことを支援するアプリです。

[日本語](#日本語) | [English](#english) | [Tiếng Việt](#tiếng-việt)

---

## 日本語

### 主な機能

**コーディング**
136問から選ぶ。問題文は日本語・英語・ベトナム語から選べて、C++・C・Java・Python・JavaScriptのどれでも提出できる → 提出するたびに全テストを実行し、判定（AC・WA・TLEなど）と得点を履歴に保存 → 間違えたら、AIコーチが「質問 → ヒント → 考え方 → 解答例」の順に助ける。次の段階は、コードを直して再提出するまで開かない → 解けたら、なぜ正しいのかを自分の言葉で説明

<img src="static/img/screenshots/coding.png" alt="問題を解く画面" width="800">

- **提出一覧** — 全員の提出を、判定・得点・実行時間・メモリとともに表示。コードを見られるのは本人だけ
- **ランキング** — 1問1点、テストごとに部分点。アカウントを得点順に表示し、名前はいつでも隠せる
- **進捗ページ** — 解けた問題、まだ解けていない問題、得点をグループ別に表示
- **アカウント** — ユーザー名とパスワードだけで登録。提出した内容がどの端末からでも開ける。登録前にブラウザーで解いた分も引き継がれる
- **多言語対応** — サイトも問題文も日本語・英語・ベトナム語。それぞれ別の言語にもできる

### 技術的な工夫

- **5つの言語を学習者自身のブラウザーで実行**。C・C++のコンパイラー、Javaのコンパイラー、PythonをWebAssemblyで動かすので、サーバーの負担も費用もなく、無限ループなどの不具合がほかの人に影響しない
- **判定はサーバーが行う**。ブラウザーが送るのは出力だけで、非公開テストの正解はページに含めない。改ざんを防ぎたい場合は、Dockerの隔離環境（`runner_service`）に切り替えられる
- **どこまで助けるかを決めるのは、AIではなくサーバーのコード**。提出する前と、コードを直す前には何も教えない
- **AIに学習者のコードを送らない**。渡すのは判定、間違えた例、学習者が書いた説明だけ。返答は表示する前に検査し、使えないときは用意した文章に切り替える
- **AIプロバイダーの自動フォールバック**（Claude → DeepSeek → Gemini → Groq のうち、キーを設定したもの）。1つのサービスが落ちても、次のプロバイダーに自動で切り替わる
- **問題の正しさを自動で確認**。すべての模範解答を実行して正しい出力を作り、3言語の文章がそろっているかも検査する

### テスト

```bash
python manage.py test
```

### 技術スタック

- **バックエンド**：Python / Django
- **データベース**：SQLite（開発）/ PostgreSQL または MySQL（本番）
- **AI**：Gemini / DeepSeek / Groq（フォールバック構成）
- **コード実行**：ブラウザー（[YoWASP Clang](https://yowasp.org)、[java-wasm](https://github.com/live-codes/java-wasm)、[Pyodide](https://pyodide.org)）/ Docker（`runner_service`、任意）
- **デプロイ**：waitress / whitenoise

> 本番環境へのデプロイ手順・セキュリティ設定は [`PRODUCTION.md`](PRODUCTION.md)、問題の作り方は [`CODING_CATALOG.md`](CODING_CATALOG.md)、コーディングの仕組みとルールは [`CODING_WORKFLOW.md`](CODING_WORKFLOW.md) にまとめてある。

### セットアップ（Mac / Linux）

```bash
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

### セットアップ（Windows）

PowerShellの場合：

```powershell
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

コマンドプロンプトの場合：

```cmd
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python -m venv venv
venv\Scripts\activate.bat
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

### トラブルシューティング（Windows）

**必要なPythonバージョン**：Python 3.12以上が必要です（`python --version` で確認できます）。インストールされていない場合は [python.org](https://www.python.org/downloads/) からダウンロードし、インストール時に「Add python.exe to PATH」に必ずチェックを入れてください。

**「このシステムではスクリプトの実行が無効になっています」と出る場合**：PowerShellで下記を実行してから、もう一度 `venv\Scripts\Activate.ps1` を試してください。

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**「'python' は、内部コマンドまたは外部コマンド...として認識されていません」と出る場合**：Pythonがインストールされていないか、PATHが通っていません。上記のPythonインストール手順を確認してください。

---

## English

### Theme

Design a learning experience that lets students think, judge, and grow for themselves in an era where using AI is taken for granted.

### Main Features

**Coding**
Choose one of 136 exercises, read it in Vietnamese, English or Japanese, and solve it in C++, C, Java, Python or JavaScript → every submission runs all tests and is kept with its verdict (AC, WA, TLE, …) and points → if it fails, the AI coach helps in the order question → hint → idea → solution, and the next step only opens after you change the program and submit it again → once it is right, explain in your own words why it works

<img src="static/img/screenshots/coding.png" alt="Solving an exercise" width="800">

- **Submissions** — Everyone's submissions with verdict, points, time and memory. Only the author can open the program
- **Ranking** — One point per exercise, shared among its tests. Accounts are listed by points and can hide their name at any time
- **Progress page** — Solved and unsolved exercises and points, by group
- **Accounts** — Sign up with just a username and a password. Submissions open on every device, including those made in the browser before signing up
- **Multilingual** — Site and exercises in Japanese, English and Vietnamese, each in a language of its own if you like

### Technical Highlights

- **Five languages run in the learner's own browser.** The C and C++ compiler, the Java compiler and Python run as WebAssembly, so the server has no load and no cost, and a buggy program (an infinite loop, say) affects nobody else
- **The server judges.** The browser only sends what the program printed, and the page never contains the right outputs of the hidden tests. Where forged results matter, an isolated Docker runner (`runner_service`) takes over
- **Server code, not the AI, decides how much help there is.** There is none before a submission, and no further step before the program was changed
- **The learner's program is never sent to the AI**, only the verdict, a failed example and what the learner wrote about it. Every answer is checked before it is shown; prepared texts replace unusable ones
- **Automatic AI provider fallback** (Claude → DeepSeek → Gemini → Groq, whichever have a key). If one provider is down, the app automatically asks the next
- **Exercises are checked automatically.** The build runs every reference solution to get the right outputs and insists on all three translations

### Tests

```bash
python manage.py test
```

### Tech Stack

- **Backend**: Python / Django
- **Database**: SQLite (development) / PostgreSQL or MySQL (production)
- **AI**: Gemini / DeepSeek / Groq (fallback chain)
- **Code execution**: browser ([YoWASP Clang](https://yowasp.org), [java-wasm](https://github.com/live-codes/java-wasm), [Pyodide](https://pyodide.org)) / Docker (`runner_service`, optional)
- **Deployment**: waitress / whitenoise

### Setup (Mac / Linux)

```bash
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

### Setup (Windows)

PowerShell:

```powershell
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

Command Prompt:

```cmd
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python -m venv venv
venv\Scripts\activate.bat
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

Programs run in your browser, so nothing else has to be started. If your `.env` still contains
`CODE_RUNNER_URL=http://127.0.0.1:8765` from an earlier version, make it empty or start the
[isolated runner](runner_service/README.md).

### Troubleshooting (Windows)

**Required Python version**: Python 3.12 or later is required (check with `python --version`). If not installed, download it from [python.org](https://www.python.org/downloads/) and make sure to check "Add python.exe to PATH" during installation.

**If you see "running scripts is disabled on this system"**: Run the following in PowerShell, then try `venv\Scripts\Activate.ps1` again.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**If you see "'python' is not recognized as an internal or external command"**: Python is not installed, or not added to PATH. Follow the installation steps above.

### More about Coding

- [`CODING_WORKFLOW.md`](CODING_WORKFLOW.md) — what a learner does, the rules of the AI coach, how programs are judged, where the code is
- [`CODING_CATALOG.md`](CODING_CATALOG.md) — how to write exercises
- [`runner_service/README.md`](runner_service/README.md) — running programs in Docker on a computer of your own
- [`PRODUCTION.md`](PRODUCTION.md) — deployment and security settings

### Use MySQL on Windows

Install MySQL Server 8 on Windows, create an `utf8mb4` database and a dedicated user, then set:

```env
DB_ENGINE=mysql
DB_NAME=ai_thinking
DB_USER=ai_thinking_user
DB_PASSWORD=replace_with_your_password
DB_HOST=127.0.0.1
DB_PORT=3306
```

Install dependencies and initialize the new database:

```powershell
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe manage.py migrate
venv\Scripts\python.exe manage.py check
```

### Optional Claude, DeepSeek or Gemini AI Coach

Claude answers first when its key is set. The key comes from the
[Claude Console](https://platform.claude.com/settings/keys) and every answer is billed there, so set a
spend limit before the site is public. The default model keeps requests for 30 days at Anthropic.

```env
ANTHROPIC_API_KEY=your-key-here
CLAUDE_MODEL=claude-opus-5-6
```

DeepSeek is the preferred fallback when Gemini quota is unavailable. Add a DeepSeek API key to
`.env`; the adapter uses the OpenAI-compatible HTTP endpoint and requires no additional SDK:

```env
DEEPSEEK_API_KEY=your-key-here
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_BASE_URL=https://api.deepseek.com
AI_PROVIDER_CLASS=apps.ai_engine.providers.deepseek.DeepSeekProvider
```

Gemini remains available by configuration:

```env
GEMINI_API_KEY=your-key-here
GEMINI_MODEL=gemini-flash-lite-latest
AI_PROVIDER_CLASS=apps.ai_engine.providers.gemini.GeminiProvider
```

With any of these keys, the AI writes the question and the hint of the coach and checks explanations. Without
one, prepared questions and hints take its place, and the learner compares the explanation with the idea.

Verify the configured provider with a data-free structured request before a demo:

```powershell
venv\Scripts\python.exe manage.py check_ai_provider
```

The command reports only a safe status code and latency; it never prints the API key.

Do not commit or paste any key into source code. When `AI_PROVIDER_CLASS` is omitted, Django tries
every provider that has a key (`ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, in this order) and
skips one that failed for a minute (15 seconds when it refused at once), or ten minutes when it rejected the key or the model. Gemini's
models are often overloaded, one at a time, so those in `GEMINI_BACKUP_MODELS` follow with the same key. When one has not
answered after 8 seconds (Claude: 20), the next is asked as well and the first answer counts. The log line
`GeminiProvider gemini-3.6-flash failed (404); skipped for 600 seconds.` names what to repair. The coach never
sends the program of a learner, only the verdict, a failed example, one line of the error message and
what the learner wrote about the program.

---

## Tiếng Việt

### Chủ đề

Trong thời đại AI được sử dụng như một điều hiển nhiên, hãy thiết kế một trải nghiệm học tập giúp sinh viên tự suy nghĩ, tự phán đoán và tự trưởng thành.

*(Bản dịch tiếng Việt được tạo tự động, mong các bạn thành viên người Việt kiểm tra lại giúp.)*

### Tính năng chính

**Lập trình (Coding)**
Chọn một trong 136 bài, đọc đề bằng tiếng Việt, tiếng Anh hoặc tiếng Nhật, rồi giải bằng C++, C, Java, Python hoặc JavaScript → mỗi lần nộp, hệ thống chạy hết các test và lưu lại kết quả (AC, WA, TLE…) cùng điểm → nếu sai, gia sư AI giúp theo thứ tự câu hỏi → gợi ý → ý tưởng → lời giải; bước sau chỉ mở khi bạn đã sửa chương trình và nộp lại → khi đúng, giải thích bằng lời của mình vì sao chương trình chạy đúng

<img src="static/img/screenshots/coding.png" alt="Trang làm bài" width="800">

- **Bài nộp** — Xem kết quả, điểm, thời gian và bộ nhớ của mọi lần nộp. Chỉ người nộp mở được chương trình của mình
- **Xếp hạng** — Mỗi bài một điểm, chia đều cho các test. Tài khoản xếp theo điểm và có thể ẩn tên bất cứ lúc nào
- **Trang tiến độ** — Bài đã giải, bài chưa giải được và điểm theo từng nhóm
- **Tài khoản** — Đăng ký chỉ cần tên đăng nhập và mật khẩu. Bài nộp mở được trên mọi máy, kể cả những bài đã làm trước khi đăng ký
- **Đa ngôn ngữ** — Trang web và đề bài đều có tiếng Nhật, tiếng Anh, tiếng Việt, và có thể chọn khác nhau

### Điểm kỹ thuật nổi bật

- **Năm ngôn ngữ chạy ngay trong trình duyệt của người học.** Trình biên dịch C và C++, trình biên dịch Java và Python chạy bằng WebAssembly, nên máy chủ không tốn tài nguyên hay chi phí, và chương trình lỗi (như lặp vô hạn) không ảnh hưởng đến người khác
- **Máy chủ là nơi chấm.** Trình duyệt chỉ gửi những gì chương trình in ra; đáp án của test ẩn không có trong trang. Khi cần chống gian lận, có thể chuyển sang dịch vụ chạy code cách ly bằng Docker (`runner_service`)
- **Code phía máy chủ quyết định giúp đến đâu, không phải AI.** Chưa nộp thì chưa có trợ giúp, chưa sửa chương trình thì chưa có bước tiếp theo
- **Chương trình của người học không bao giờ được gửi cho AI**, chỉ có kết quả, một ví dụ sai và lời mô tả của người học. Câu trả lời được kiểm tra trước khi hiện ra; nếu không dùng được thì thay bằng nội dung soạn sẵn
- **Tự động chuyển đổi giữa các nhà cung cấp AI** (Claude → DeepSeek → Gemini → Groq, chỉ dùng những nơi đã có khoá). Nếu một dịch vụ gặp sự cố, ứng dụng tự hỏi nơi tiếp theo
- **Đề bài được kiểm tra tự động.** Mọi lời giải mẫu đều được chạy để lấy đáp án, và mỗi đề phải có đủ ba ngôn ngữ

### Kiểm thử

```bash
python manage.py test
```

### Công nghệ sử dụng

- **Backend**: Python / Django
- **Cơ sở dữ liệu**: SQLite (phát triển) / PostgreSQL hoặc MySQL (production)
- **AI**: Gemini / DeepSeek / Groq (cấu hình dự phòng)
- **Thực thi code**: trình duyệt ([YoWASP Clang](https://yowasp.org), [java-wasm](https://github.com/live-codes/java-wasm), [Pyodide](https://pyodide.org)) / Docker (`runner_service`, tùy chọn)
- **Triển khai**: waitress / whitenoise

### Cài đặt (Mac / Linux)

```bash
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

### Cài đặt (Windows)

PowerShell:

```powershell
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

Command Prompt:

```cmd
git clone https://github.com/ai-thinking-team/AI-thinking.git
cd AI-thinking
python -m venv venv
venv\Scripts\activate.bat
pip install -r requirements.txt
python -c "from django.core.management.utils import get_random_secret_key; open('.env','w').write(f'SECRET_KEY={get_random_secret_key()}\n')"
python manage.py migrate
python manage.py runserver
```

### Xử lý sự cố (Windows)

**Phiên bản Python cần thiết**: Cần Python 3.12 trở lên (kiểm tra bằng `python --version`). Nếu chưa cài đặt, hãy tải từ [python.org](https://www.python.org/downloads/) và nhớ tích vào "Add python.exe to PATH" khi cài đặt.

**Nếu gặp lỗi "running scripts is disabled on this system"**: Chạy lệnh sau trong PowerShell, sau đó thử lại `venv\Scripts\Activate.ps1`.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**Nếu gặp lỗi "'python' is not recognized as an internal or external command"**: Python chưa được cài đặt, hoặc chưa được thêm vào PATH. Làm theo các bước cài đặt ở trên.
