"""Heal bench-unit containers/image left broken by a host restart.

Bench containers are created outside docker-compose (see
``benches.docker_client``), so a plain ``docker compose up -d`` never starts
them back up. Three distinct failure modes have each shown up in practice,
and this command fixes all of them:

- The container is just stopped: started back up as-is.
- The container is stopped *and* points at a network ID that no longer
  exists (e.g. after ``docker compose down`` recreated ``frappe-platform-net``
  with a new ID): reconnected to the current network, then started.
- The container (or the whole bench unit) was removed outright - not just
  stopped - e.g. after a host prune: recreated from scratch, reusing the
  bench's existing data volume.
- The bench image itself is missing (nothing ever built it on this host):
  built before anything above is attempted, so a recreate has something to
  run.

Run on every API container startup so none of this depends on a human
remembering a manual step after any of those events.
"""
import docker
from django.conf import settings
from django.core.management.base import BaseCommand

from benches.container_exec import get_client
from benches.docker_client import ensure_bench_image, recreate_bench_containers
from benches.models import Bench


class Command(BaseCommand):
    """Heal bench-unit containers and image left broken by a host restart."""

    help = 'Rebuild the bench image if missing, and reconnect/start/recreate bench-unit containers.'

    def handle(self, *args, **options):
        """Run the command."""
        self.stdout.write('Ensuring bench image is available...')
        ensure_bench_image(on_output=self.stdout.write)

        client = get_client()
        network = client.networks.get(settings.DOCKER_NETWORK_NAME)

        for bench in Bench.objects.filter(status=Bench.STATUS_ACTIVE):
            try:
                client.containers.get(bench.container_name)
            except docker.errors.NotFound:
                # The main container is gone outright - rather than patch up
                # whichever of the other two happen to still exist, remove
                # anything left (a no-op for ones already gone) and recreate
                # the whole unit fresh against its existing data volume.
                self.stdout.write(f'{bench.container_name} is missing; recreating bench "{bench.name}"...')
                recreate_bench_containers(bench)
                self.stdout.write(self.style.SUCCESS(f'Recreated bench "{bench.name}".'))
                continue

            for name in (
                bench.redis_cache_container_name,
                bench.redis_queue_container_name,
                bench.container_name,
            ):
                try:
                    container = client.containers.get(name)
                except docker.errors.NotFound:
                    continue

                attached = container.attrs['NetworkSettings']['Networks'].get(settings.DOCKER_NETWORK_NAME)
                # A container stopped before the network was recreated (e.g.
                # by `docker compose down`) still carries an entry under the
                # same network *name*, but it points at the old, now-deleted
                # network *ID* - comparing names alone would wrongly call it
                # attached.
                if attached is None or attached.get('NetworkID') != network.id:
                    if attached is not None:
                        network.disconnect(container, force=True)
                    network.connect(container)
                    self.stdout.write(f'Reconnected {name} to {settings.DOCKER_NETWORK_NAME}.')

                container.reload()
                if container.status != 'running':
                    container.start()
                    self.stdout.write(self.style.SUCCESS(f'Started {name}.'))
