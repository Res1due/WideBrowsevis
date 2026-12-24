"""CLI parsing only; the pipeline owns execution and retries."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys
from . import common, pipeline


def build_parser():
    parser = argparse.ArgumentParser(description='Run a single case or a batch through generation and L1/L2/L3 evaluation.',
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter, allow_abbrev=False)
    parser.add_argument('--run-mode', choices=['single', 'batch'], default='single',
                        help='Run one --case or a batch from configured cases_root; separate from generation --mode')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--batch', type=int, help='Run the first N cases')
    selection.add_argument('--last', type=int, help='Run the last N cases')
    selection.add_argument('--cases', help='Case IDs or inclusive ranges, e.g. case_003,case_139-case_148')
    parser.add_argument('--case', default=common.CASE_ID,
                        help='Case ID (e.g. case_001); public task is read from the active route in datasets/ and references from reference/<lang>/<id>/gold/')
    parser.add_argument('--submission', type=Path, help='Evaluate an existing Appendix F JSON submission instead of generating one')
    parser.add_argument('--provider', default='deepseek',
                        help='A top-level providers configuration name or alias; GPT evaluation stays fixed')
    parser.add_argument('--model', default='deepseek-v4-pro',
                        help='Generation model ID; specify both --provider and --model when changing company')
    parser.add_argument('--mode', choices=['search', 'no_browse', 'agent', 'all'], default='search',
                        help='Generation paradigm: native search, direct generation, a tool-calling Agent, '
                             'or all three in one batch')
    parser.add_argument('--agent-max-steps', type=int, default=None, help='Override agent.limits.max_steps from bv_config.json')
    parser.add_argument('--agent-timeout', type=int, default=None, help='Override agent.limits.timeout_seconds; excludes final evaluation')
    parser.add_argument('--reevaluate-l2', type=Path, help='Re-evaluate L2 of an existing run; no generation or L3 request')
    return parser


def main(argv=None):
    parser = build_parser()
    supplied = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(supplied)
    if args.reevaluate_l2:
        if any(arg.split('=',1)[0] in {'--submission','--provider','--model','--mode','--agent-max-steps','--agent-timeout','--run-mode','--batch','--last','--cases'} for arg in supplied):
            parser.error('--reevaluate-l2 only accepts an optional --case override')
        override = args.case if any(arg.split('=',1)[0] == '--case' for arg in supplied) else None
        return pipeline.reevaluate_l2(args.reevaluate_l2, override)
    if args.submission and any(arg.split('=', 1)[0] in {'--provider', '--model', '--mode', '--agent-max-steps', '--agent-timeout'} for arg in supplied):
        parser.error('--submission cannot be combined with --provider, --model or --mode; it does not generate a new answer')
    if any(v is not None and v <= 0 for v in [args.agent_max_steps, args.agent_timeout]):
        parser.error('Agent budgets must be positive')
    if args.mode not in ('agent', 'all') and any(arg.split('=', 1)[0] in {'--agent-max-steps', '--agent-timeout'} for arg in supplied):
        parser.error('Agent budget options require --mode agent or all')
    if args.mode == 'all' and args.run_mode != 'batch':
        parser.error('--mode all requires --run-mode batch')
    if args.run_mode == 'batch':
        if all(value is None for value in (args.batch, args.last, args.cases)):
            parser.error('--run-mode batch requires --batch, --last or --cases')
        if any(value is not None and value <= 0 for value in (args.batch, args.last)):
            parser.error('Batch case count must be positive')
        if args.submission or any(arg.split('=', 1)[0] == '--case' for arg in supplied):
            parser.error('Batch mode uses cases_root and cannot be combined with --case or --submission')
        from . import batch
        return batch.run(args)
    if any(value is not None for value in (args.batch, args.last, args.cases)):
        parser.error('--batch, --last and --cases require --run-mode batch')
    return pipeline.run(args)
