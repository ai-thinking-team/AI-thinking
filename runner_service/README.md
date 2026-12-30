# Isolated runner

Optional. Without it, programs run in the learner's own browser, which costs nothing and needs no server, but a
learner who knows how can forge a result. This service runs them on a computer of yours instead, so use it
when results must be trusted. It needs Docker; Render's free web services do not offer that.

```text
website ── POST /execute {language, source, inputs, seconds} ──> server.py ──> one container per program (harness.py)
        <── {"errors": "…"} or {"cases": [{status, time, memory, output, log, error}, …]} ──
```

The runner never sees the right outputs; the website compares them (`apps/coding_quiz/judging.py`).

## Start it

Windows, in a second PowerShell (Docker Desktop with the WSL 2 backend must be installed; on Windows Home
run `enable_wsl_features.ps1` as Administrator first and restart):

```powershell
powershell -ExecutionPolicy Bypass -File .\runner_service\start.ps1
```

The first start builds the image, which takes a few minutes and about 800 MB. Later, `-SkipBuild` skips that.

Mac or Linux:

```bash
docker build -t ai-thinking-code-runner:local runner_service
python -m runner_service.server
```

Then put its address into `.env` and restart Django:

```env
CODE_RUNNER_URL=http://127.0.0.1:8765
```

`http://127.0.0.1:8765/health` answers `{"status": "ok"}`. In development, Django also starts the service by
itself when a program is submitted, unless `CODE_RUNNER_AUTOSTART=false`; build the image beforehand. When the
service gives no result, the submission is saved as "not judged" (IE) and does not count; the terminal of
the service names the reason.

## Limits of a program

Each submission gets a new container that is removed afterwards: no network, read-only files except a small
`/tmp`, an ordinary user without any privileges, one CPU, 768 MB and 128 processes. Inside it, `harness.py`
allows every test the time of its language (`apps/code_runner/languages.py`), 256 MB, a 64 MB stack and 64 KB of
output, and the compiler 20 seconds.

| Language | Compiler or interpreter in the image (Ubuntu 24.04) |
|---|---|
| C, C++ | GCC 13, `-std=gnu17` and `-std=gnu++17`, `-O2` |
| Java | OpenJDK 21 |
| Python | Python 3.12 |
| JavaScript | Node.js 18 |

## Settings of the service

| Variable | Default | |
|---|---|---|
| `RUNNER_HOST`, `RUNNER_PORT` | `127.0.0.1`, `8765` | where it listens |
| `RUNNER_AUTH_TOKEN` | empty | the website sends it as `CODE_RUNNER_AUTH_TOKEN`; required when other computers can reach the service |
| `RUNNER_PARALLEL` | `2` | programs at the same time; the others wait |
| `RUNNER_IMAGE`, `DOCKER_BIN` | `ai-thinking-code-runner:local`, `docker` | |

Whoever can use Docker controls the computer. Give the service a machine without other secrets, and keep it
behind HTTPS and the token when the website is somewhere else.

## Tests

```bash
python manage.py test runner_service
```

The tests of `harness.py` run on Linux with the program `time`; each language is skipped where its compiler is
not installed. The service itself is tested without Docker.
