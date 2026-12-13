from django_tasks import task

from .builds import follow_deployment, run_deployment
from .snapshots import drain


@task()
def process_dirty_snapshots():
    drain()


@task()
def trigger_build(deployment_id: int):
    run_deployment(deployment_id)


@task()
def sync_deployment(deployment_id: int):
    follow_deployment(deployment_id)
