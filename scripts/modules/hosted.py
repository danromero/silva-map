"""The hosted map on the owner's own Cloudflare account: zones, tasks, notes, routes, hikes and pins sync, and map edits.
Map edits need [deploy] github_repo."""
import modules

NAME = 'hosted'
SUMMARY = 'The hosted map on Cloudflare, with sync and map edits'
REQUIRES = ('package',)
WRAPS = ('cloud/', 'cloud_deploy.py')
FETCH_NOTE = 'no fetcher'


def ready(ctx):
    if not ctx.cfg.deploy.is_set:
        return '[deploy] map_host is not set'
    return None


def describe(ctx):
    return f'deploys to {ctx.cfg.deploy.map_host}' + ('' if ctx.cfg.deploy.github_repo else '; map edits are off without [deploy] github_repo')


def build(ctx):
    """Declaration only: the Worker and its page are built and deployed by cloud_deploy.py."""
    raise modules.Skip('built by cloud_deploy.py')
