"""Command line: python3 -m zeus_ci <command>. Each command is one step of a reusable workflow."""
import argparse
import os
import sys

from zeus_ci import __version__, feedback, gitops, main_ci, promote, runner


def write_output(**values):
    """Print values and, on a runner, add them to the step's outputs. Values never hold newlines."""
    path = os.environ.get('GITHUB_OUTPUT')
    for key, value in values.items():
        print(f'{key}={value}')
        if path:
            with open(path, 'a') as handle:
                handle.write(f'{key}={value}\n')


def enter_repo(path):
    """Work inside the caller's checkout without letting it shadow the package or the standard library.

    The workflows start Python from an empty folder. Under `python3 -m` the start folder is on sys.path by its
    absolute path, which stays and is harmless only because that folder is empty; the verified wheel on PYTHONPATH
    is what imports. Only an empty-string entry (as under `-c`) is dropped, because it would follow the working
    directory into the checkout for every import after the move.
    """
    sys.path[:] = [entry for entry in sys.path if entry != '']
    os.chdir(path)


def build_parser():
    parser = argparse.ArgumentParser(prog='zeus_ci')
    parser.add_argument('--version', action='version', version=__version__)
    parser.add_argument('--repo', help='The caller checkout to work in; default is the current folder.')
    sub = parser.add_subparsers(dest='command', required=True)

    step = sub.add_parser('settle', help='act on a main suite result')
    step.add_argument('--result', required=True, choices=main_ci.RESULTS)
    step.add_argument('--sha', required=True)
    step.add_argument('--run-url', required=True)
    step.add_argument('--log')
    step.add_argument('--green', default='green')
    step.add_argument('--remote', help='Where to push; default git@github.com:$GITHUB_REPOSITORY.git.')

    step = sub.add_parser('promote', help='move stable forward and tag it')
    step.add_argument('--commit', required=True)
    step.add_argument('--version-number', required=True, dest='release')
    step.add_argument('--suite-workflow', required=True)
    step.add_argument('--tag-prefix', default='zeus-v')
    step.add_argument('--stable', default='stable')
    step.add_argument('--green', default='green')
    step.add_argument('--main', default='main')
    step.add_argument('--remote', help='Where to push; default git@github.com:$GITHUB_REPOSITORY.git.')

    step = sub.add_parser('feedback-select', help='decide whether an issue may be triaged')
    step.add_argument('--event-file', required=True)
    step.add_argument('--label', default='feedback')
    step.add_argument('--enabled', required=True, choices=('true', 'false'))
    step.add_argument('--prefix', required=True)

    step = sub.add_parser('runner', help='check a runs-on value')
    step.add_argument('--value', default='')
    step.add_argument('--default', default='ubuntu-latest')

    sub.add_parser('doctor', help='print what a caller can see, using no secret')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.repo:
        enter_repo(args.repo)
    if args.command == 'settle':
        for line in main_ci.settle(args.result, args.sha, args.run_url, args.log, args.green, args.remote):
            print(line)
    elif args.command == 'promote':
        remote = args.remote or gitops.caller_remote()
        with gitops.deploy_key(gitops.require_deploy_key()):
            print(promote.promote(args.commit, args.release, remote, args.suite_workflow, args.tag_prefix,
                                  args.stable, args.green, args.main))
    elif args.command == 'feedback-select':
        eligible, branch, reason = feedback.select_from_file(args.event_file, args.label, args.enabled == 'true',
                                                             args.prefix)
        write_output(eligible=str(eligible).lower(), branch=branch, reason=reason)
    elif args.command == 'runner':
        write_output(runs_on=runner.resolve(args.value, args.default))
    else:
        write_output(version=__version__, python=sys.version.split()[0],
                     repository=os.environ.get('GITHUB_REPOSITORY', ''),
                     runner=os.environ.get('RUNNER_NAME', ''))


if __name__ == '__main__':
    sys.exit(main())
