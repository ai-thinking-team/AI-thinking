"""Runs every program in a container of its own.

POST /execute takes {"language", "source", "inputs", "seconds"} and answers what harness.py writes.
Anything but a result is an error status, which the website shows as "not judged".
"""
import hmac
import json
import logging
import os
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get('RUNNER_HOST', '127.0.0.1')
PORT = int(os.environ.get('RUNNER_PORT', '8765'))
IMAGE = os.environ.get('RUNNER_IMAGE', 'ai-thinking-code-runner:local')
DOCKER = os.environ.get('DOCKER_BIN', 'docker')
AUTH_TOKEN = os.environ.get('RUNNER_AUTH_TOKEN', '')
# How many programs run at the same time; the others wait. Each may use one CPU and 768 MB.
PARALLEL = int(os.environ.get('RUNNER_PARALLEL', '2'))
MAX_REQUEST = 2_000_000
# Besides the tests: starting a container, compiling, and removing the container.
OVERHEAD_SECONDS = 45

LOGGER = logging.getLogger('runner')
free = threading.BoundedSemaphore(PARALLEL)


class RunnerError(RuntimeError):
    pass


def command(name):
    # Without --init: a program could reach the output of that helper, but not the one of harness.py.
    return [
        DOCKER, 'run', '--rm', '--interactive', '--name', name, '--pull', 'never',
        '--network', 'none',
        '--memory', '768m', '--memory-swap', '768m', '--cpus', '1', '--pids-limit', '128',
        '--read-only', '--tmpfs', '/tmp:rw,exec,nosuid,nodev,size=64m',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
        IMAGE,
    ]


def checked(job):
    """The job without anything that does not belong to it. Raises ValueError if it is not one."""
    if not isinstance(job, dict):
        raise ValueError('The job must be an object.')
    language, source, inputs, seconds = (job.get(name) for name in ('language', 'source', 'inputs', 'seconds'))
    if not isinstance(language, str) or not isinstance(source, str):
        raise ValueError('The language and the source must be texts.')
    if not isinstance(inputs, list) or not all(isinstance(given, str) for given in inputs):
        raise ValueError('The inputs must be a list of texts.')
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= 60:
        raise ValueError('The seconds must be a number up to 60.')
    return {'language': language, 'source': source, 'inputs': inputs, 'seconds': seconds}


def execute(job):
    name = f'trellis-run-{uuid.uuid4().hex}'
    start = time.monotonic()
    try:
        with free:
            process = subprocess.run(
                command(name), input=json.dumps(job).encode('utf-8'), capture_output=True, check=False,
                timeout=OVERHEAD_SECONDS + len(job['inputs']) * job['seconds'],
            )
        if process.returncode:
            raise RunnerError(process.stderr.decode('utf-8', 'replace').strip()[-500:] or 'The container failed.')
        return json.loads(process.stdout)
    except subprocess.TimeoutExpired:
        # Ending the Docker client does not end the container.
        subprocess.run([DOCKER, 'rm', '--force', name], capture_output=True, timeout=30, check=False)
        raise RunnerError('The container did not finish.') from None
    except OSError as error:
        raise RunnerError(f'Docker could not be started: {error}') from error
    except json.JSONDecodeError as error:
        raise RunnerError('The container gave no result.') from error
    finally:
        LOGGER.info(
            '%s: %s, %d tests, %.1f s', name, job['language'], len(job['inputs']), time.monotonic() - start,
        )


class Handler(BaseHTTPRequestHandler):
    def answer(self, status, data):
        body = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer(*((200, {'status': 'ok'}) if self.path == '/health' else (404, {'error': 'Not found.'})))

    def do_POST(self):
        # The body stays unread when the request is refused.
        self.close_connection = True
        if self.path != '/execute':
            return self.answer(404, {'error': 'Not found.'})
        if AUTH_TOKEN and not hmac.compare_digest(
            self.headers.get('X-Runner-Token', '').encode('utf-8'), AUTH_TOKEN.encode('utf-8'),
        ):
            return self.answer(403, {'error': 'The token is not right.'})
        length = self.headers.get('Content-Length', '')
        if not length.isdecimal() or int(length) > MAX_REQUEST:
            return self.answer(413, {'error': f'At most {MAX_REQUEST} bytes.'})
        try:
            job = checked(json.loads(self.rfile.read(int(length))))
        except ValueError as error:
            return self.answer(400, {'error': str(error)})
        try:
            return self.answer(200, execute(job))
        except RunnerError as error:
            LOGGER.error('%s', error)
            return self.answer(503, {'error': str(error)})

    def log_message(self, *args):
        """Every run is logged by execute()."""


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if HOST not in {'127.0.0.1', 'localhost', '::1'} and not AUTH_TOKEN:
        raise SystemExit('Set RUNNER_AUTH_TOKEN: other computers can reach this address.')
    LOGGER.info('Listening on http://%s:%d', HOST, PORT)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == '__main__':
    main()
