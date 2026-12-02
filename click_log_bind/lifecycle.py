import atexit
import logging
import os
import subprocess
import sys
from contextlib import suppress
from threading import Lock

from django.conf import settings


logger = logging.getLogger(__name__)


class IntegrationService:
    def __init__(self):
        self.lock = Lock()
        self.owner = None
        self.process = None

    def start(self):
        with self.lock:
            if self.process is not None:
                # With WSGI preloading, the server parent already owns the dispatcher.
                if self.owner != os.getpid() or self.process.poll() is None:
                    return
                self.process.stdin.close()
                self.process = None
            command = [sys.executable, str(settings.BASE_DIR / 'manage.py'), 'run_integrations', '--attached']
            try:
                self.process = subprocess.Popen(
                    command, cwd=settings.BASE_DIR, stdin=subprocess.PIPE, start_new_session=os.name != 'nt',
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0,
                )
            except OSError:
                logger.exception('Не удалось запустить диспетчер интеграций.')
            else:
                self.owner = os.getpid()

    def stop(self):
        with self.lock:
            if self.process is None or self.owner != os.getpid():
                return
            process = self.process
            self.process = None
            # The byte requests shutdown even when forked web workers still hold the pipe.
            # EOF requests shutdown when the owner exits without running this method.
            with suppress(OSError):
                process.stdin.write(b'\n')
                process.stdin.flush()
            with suppress(OSError):
                process.stdin.close()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


integration_service = IntegrationService()
atexit.register(integration_service.stop)
