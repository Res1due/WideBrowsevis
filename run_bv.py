"""CLI entry point; see evaluation/docs/README.md for the architecture and guides."""
import sys


def main(argv=None):
    from evaluation.cli import main as run
    return run(argv)


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        # Only the offline Docker entry point executes submitted chart code.
        from evaluation.execution.rendering import worker
        worker()
    else:
        sys.exit(main())
