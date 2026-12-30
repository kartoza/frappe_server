"""Docker orchestration for bench-unit containers.

A "bench unit" is the group of 3 containers (bench, redis-cache, redis-queue)
plus 1 volume that make up a single :class:`benches.models.Bench`. These are
created/removed dynamically via the Docker API rather than declared in
docker-compose.yml, since the set of benches is user-managed at runtime.
"""
import time

import docker
from django.conf import settings

from .container_exec import get_client, run_command, tail_container_logs

REDIS_IMAGE = 'redis:7-alpine'

# The bench-unit Dockerfile/entrypoint, baked into this image at
# deployment/docker/Dockerfile's `COPY deployment/bench_image /app/bench_image`
# specifically so building it never depends on anything outside this
# container - not an operator's manual `docker build`, not an external CI
# pipeline that may or may not run before a bench is created.
BENCH_IMAGE_BUILD_PATH = '/app/bench_image'


def bench_image_exists():
    """Whether settings.BENCH_IMAGE_TAG is already present on this Docker host."""
    client = get_client()
    try:
        client.images.get(settings.BENCH_IMAGE_TAG)
        return True
    except docker.errors.ImageNotFound:
        return False


def build_bench_image(on_output=None):
    """Build (or rebuild) the shared bench-unit image from its Dockerfile.

    Always builds, whether or not an image with this tag already exists —
    callers that only want to fill in a missing image should check
    :func:`bench_image_exists` first (see :func:`ensure_bench_image`).
    """
    client = get_client()
    build_log = client.api.build(
        path=BENCH_IMAGE_BUILD_PATH,
        tag=settings.BENCH_IMAGE_TAG,
        rm=True,
        decode=True,
    )
    for chunk in build_log:
        if on_output and 'stream' in chunk:
            on_output(chunk['stream'])
        if 'error' in chunk:
            raise RuntimeError(chunk['error'])


def ensure_bench_image(on_output=None):
    """Build the bench image only if it's missing.

    Called before every bench creation and on every API container startup
    (see benches.management.commands.reconcile_benches) so a missing image
    - e.g. after a host prune, or on a fresh host that's never run a build
    pipeline for it - gets filled in automatically instead of failing with
    a confusing "pull access denied" the first time something tries to use it.
    """
    if bench_image_exists():
        return
    build_bench_image(on_output=on_output)


def create_bench_containers(bench):
    """Create and start the volume + 3 containers that make up a bench unit."""
    client = get_client()
    network = settings.DOCKER_NETWORK_NAME

    client.volumes.create(name=bench.volume_name)

    client.containers.run(
        REDIS_IMAGE,
        name=bench.redis_cache_container_name,
        network=network,
        detach=True,
        restart_policy={'Name': 'unless-stopped'},
    )
    client.containers.run(
        REDIS_IMAGE,
        name=bench.redis_queue_container_name,
        network=network,
        detach=True,
        restart_policy={'Name': 'unless-stopped'},
    )
    client.containers.run(
        settings.BENCH_IMAGE_TAG,
        name=bench.container_name,
        network=network,
        detach=True,
        restart_policy={'Name': 'unless-stopped'},
        environment={
            'FRAPPE_BRANCH': bench.frappe_branch,
            'MARIADB_HOST': settings.MARIADB_HOST,
            'MARIADB_PORT': '3306',
            'REDIS_CACHE_HOST': bench.redis_cache_container_name,
            'REDIS_QUEUE_HOST': bench.redis_queue_container_name,
            'REDIS_PORT': '6379',
        },
        volumes={bench.volume_name: {'bind': '/home/frappe', 'mode': 'rw'}},
    )


def remove_bench_containers(bench, remove_volume=True):
    """Stop and remove all 3 containers (and optionally the volume) for a bench."""
    client = get_client()
    for name in (
        bench.container_name,
        bench.redis_cache_container_name,
        bench.redis_queue_container_name,
    ):
        try:
            client.containers.get(name).remove(force=True)
        except docker.errors.NotFound:
            pass

    if remove_volume:
        try:
            client.volumes.get(bench.volume_name).remove(force=True)
        except docker.errors.NotFound:
            pass


def recreate_bench_containers(bench):
    """Stop and recreate a bench's 3 containers from the current image, keeping its data volume.

    Used to pick up a freshly (re)built bench image on an already-running
    bench — just rebuilding the image has no effect on containers already
    running from the old one.
    """
    remove_bench_containers(bench, remove_volume=False)
    create_bench_containers(bench)


def wait_for_bench_ready(bench, timeout=300, interval=5, on_output=None, since=None):
    """Poll a bench container until its web process accepts connections.

    Also tails the container's own stdout/stderr (the entrypoint's
    ``bench init`` output, which can run for most of this wait) into
    ``on_output`` each iteration, so there's something to show while
    this otherwise-silent wait is in progress.

    :param since: Unix timestamp to start tailing logs from. Pass the time
        just before the container was created so none of the entrypoint's
        early output (DB/Redis wait, ``bench init`` start) is missed;
        defaults to now.

    :raises TimeoutError: if the bench isn't ready within ``timeout`` seconds.
    """
    deadline = time.time() + timeout
    last_error = ''
    since = since if since is not None else time.time()
    while time.time() < deadline:
        if on_output:
            since, new_output = tail_container_logs(bench.container_name, since)
            if new_output:
                on_output(new_output)
        try:
            exit_code, _ = run_command(
                bench.container_name,
                ['curl', '-s', '-o', '/dev/null', 'http://localhost:8000'],
            )
            if exit_code == 0:
                return
            last_error = f'curl exited with code {exit_code}'
        except docker.errors.APIError as exc:
            last_error = str(exc)
        time.sleep(interval)

    raise TimeoutError(
        f'Bench {bench.name} did not become ready within {timeout}s: {last_error}'
    )
