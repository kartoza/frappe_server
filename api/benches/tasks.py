"""Celery tasks for bench-unit lifecycle (create/delete)."""
import time

from celery import shared_task

from .docker_client import (
    build_bench_image,
    create_bench_containers,
    ensure_bench_image,
    recreate_bench_containers,
    remove_bench_containers,
    wait_for_bench_ready,
)
from .models import Bench


@shared_task
def create_bench_task(bench_id, job_id):
    """Create a bench's containers/volume and wait for it to come up.

    Rolls back anything already created if any step fails.
    """
    from sites.models import Job  # avoid a cross-app import cycle at module load

    bench = Bench.objects.get(pk=bench_id)
    job = Job.objects.get(pk=job_id)
    job.mark_running()

    try:
        job.append_log('Ensuring the bench image is available...\n')
        ensure_bench_image(on_output=job.append_log)
        job.append_log(
            f'Creating bench "{bench.name}" on branch {bench.frappe_branch}...\n'
        )
        since = time.time()
        create_bench_containers(bench)
        job.append_log('Waiting for bench to become ready...\n')
        wait_for_bench_ready(bench, on_output=job.append_log, since=since)
        bench.status = Bench.STATUS_ACTIVE
        bench.save(update_fields=['status'])
        job.append_log('Bench is active.\n')
        job.mark_success()
    except Exception as exc:  # noqa: BLE001 - must always resolve the job
        job.append_log(f'Bench creation failed: {exc}\n')
        try:
            remove_bench_containers(bench, remove_volume=True)
        except Exception as cleanup_exc:  # noqa: BLE001
            job.append_log(f'Cleanup after failure also failed: {cleanup_exc}\n')
        bench.status = Bench.STATUS_ERROR
        bench.error_message = str(exc)
        bench.save(update_fields=['status', 'error_message'])
        job.mark_failed(str(exc))


@shared_task
def delete_bench_task(bench_id, job_id):
    """Remove a bench's containers/volume and delete its DB row."""
    from sites.models import Job

    bench = Bench.objects.get(pk=bench_id)
    job = Job.objects.get(pk=job_id)
    job.mark_running()

    try:
        job.append_log(f'Deleting bench "{bench.name}"...\n')
        remove_bench_containers(bench, remove_volume=True)
        bench.delete()
        job.mark_success()
    except Exception as exc:  # noqa: BLE001
        job.append_log(f'Bench deletion failed: {exc}\n')
        bench.status = Bench.STATUS_ERROR
        bench.error_message = str(exc)
        bench.save(update_fields=['status', 'error_message'])
        job.mark_failed(str(exc))


@shared_task
def rebuild_bench_image_task(job_id):
    """Rebuild the shared bench image, then restart every active bench's containers onto it.

    A plain image rebuild has no effect on containers already running from
    the old one, so this also recreates each one (keeping its data volume)
    so the rebuild is actually picked up — the single action behind the
    platform's "Rebuild bench image" button.
    """
    from sites.models import Job

    job = Job.objects.get(pk=job_id)
    job.mark_running()
    errors = []

    try:
        job.append_log('Rebuilding bench image...\n')
        build_bench_image(on_output=job.append_log)
        job.append_log('Bench image rebuilt.\n\n')

        for bench in Bench.objects.filter(status=Bench.STATUS_ACTIVE):
            job.append_log(f'Restarting "{bench.name}" onto the new image...\n')
            try:
                since = time.time()
                recreate_bench_containers(bench)
                wait_for_bench_ready(bench, on_output=job.append_log, since=since)
                job.append_log(f'"{bench.name}" is back up.\n\n')
            except Exception as exc:  # noqa: BLE001 - one bench failing shouldn't stop the rest
                errors.append(f'{bench.name}: {exc}')
                job.append_log(f'Failed to restart "{bench.name}": {exc}\n\n')

        if errors:
            job.mark_failed('; '.join(errors))
        else:
            job.append_log('Done.\n')
            job.mark_success()
    except Exception as exc:  # noqa: BLE001 - the image build itself failed
        job.append_log(f'Bench image rebuild failed: {exc}\n')
        job.mark_failed(str(exc))
