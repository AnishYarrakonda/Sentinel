"""The order of the gusts: shuffled, but balanced.

A block holds every condition once, in a random order. So after 10 blocks every
condition has had 10 gusts, and a slow change (a warmer room, a worn propeller)
hits all of them about equally.

    python -m rig.plan make gust_plans/main.json --kind main
    python -m rig.plan show gust_plans/main.json
    python -m rig.plan redo gust_plans/main.json 17 off_spot_before_gust
    python -m rig.plan redo_all gust_plans/main.json analysis_out/fly_again.csv

The kinds:
  main              the six main tests with three gusts: 18 per block
  main_with_delays  the same 18 plus the 8 delay tests, all mixed: 26 per block
  spacing           T4, T5 and T6 with the follower 0.75 m behind: 3 per block

The plan file is never changed after it is made, and it keeps the random seed.
What happened to each gust goes in a second file next to it, one line per try.
"""

import argparse
import csv
import json
import os
import random

from shared.gust_log import DISCARD_REASONS
from shared.settings import SettingWrong, load

KINDS = {'main': 'block_size', 'main_with_delays': 'main_with_delays_block_size',
         'spacing': 'spacing_block_size'}
PROGRESS_COLUMNS = ['planned_number', 'run_name', 'gust_number', 'valid', 'discard_reason']


def conditions(settings, kind):
    """Every condition of this kind, once: (test, gust type, added delay, spacing)."""
    get = lambda name: settings.get('gust_schedule.' + name)
    if kind not in KINDS:
        raise SettingWrong('A plan is one of: ' + ', '.join(KINDS))
    if kind == 'spacing':
        gust = settings.get('analysis.delay_sweep_gust')
        found = [(test, gust, 0, 'near') for test in ('T4', 'T5', 'T6')]
    else:
        found = [(test, gust, 0, 'main') for test in settings.names('tests')
                 for gust in get('main_gusts')]
    if kind == 'main_with_delays':
        gust = settings.get('analysis.delay_sweep_gust')
        found += [('T5', gust, delay, 'main') for delay in get('delay_sweep_scout_ms')]
        found += [('T6', gust, delay, 'main') for delay in get('delay_sweep_reference_ms')]
    if len(found) != get(KINDS[kind]) or len(set(found)) != len(found):
        raise SettingWrong('gust_schedule.%s says %d, but there are %d different conditions'
                           % (KINDS[kind], get(KINDS[kind]), len(set(found))))
    return found


def make_plan(settings, kind, blocks=None, seed=None, used_for='flight'):
    """used_for is flight, rehearsal (real fans, no drones) or pretend."""
    blocks = blocks or settings.get('gusts_needed.per_condition')
    seed = settings.get('run.random_seed') if seed is None else seed
    dice = random.Random(seed)
    gusts = []
    for block in range(1, blocks + 1):
        order = conditions(settings, kind)
        dice.shuffle(order)
        if settings.get('gust_schedule.one_controller_at_a_time'):
            names = ['pid', 'learning']
            dice.shuffle(names)
            order.sort(key=lambda c: names.index(settings.get('tests.%s.controller' % c[0])))
        for test, gust, delay, spacing in order:
            gusts.append({'planned_number': len(gusts) + 1, 'block_number': block, 'test': test,
                          'gust_type': gust, 'added_delay_ms': delay, 'spacing': spacing})
    return {'kind': kind, 'used_for': used_for, 'random_seed': seed, 'blocks': blocks,
            'gusts': gusts}


def wait_s(settings, seed, planned_number, attempt):
    """The random wait before a gust. The same seed always gives the same waits."""
    dice = random.Random('%s-%s-%s' % (seed, planned_number, attempt))
    return dice.uniform(settings.get('gust_schedule.wait_min_s'),
                        settings.get('gust_schedule.wait_max_s'))


class GustPlan:
    """A plan file plus its progress file."""

    def __init__(self, file):
        self.file = file
        self.progress_file = os.path.splitext(file)[0] + '.progress.csv'
        with open(file) as f:
            plan = json.load(f)
        self.kind, self.used_for = plan['kind'], plan['used_for']
        self.seed, self.gusts = plan['random_seed'], plan['gusts']
        self.tries = {}     # planned number (as text) -> its lines, oldest first. Keeps next() fast
        if os.path.exists(self.progress_file):
            with open(self.progress_file, newline='') as f:
                for row in csv.DictReader(f):
                    self.tries.setdefault(row['planned_number'], []).append(row)

    @classmethod
    def create(cls, file, plan):
        os.makedirs(os.path.dirname(file) or '.', exist_ok=True)
        with open(file, 'x') as f:       # 'x' refuses to write over a plan
            json.dump(plan, f, indent=1)
        return cls(file)

    def tries_of(self, gust):
        return self.tries.get(str(gust['planned_number']), [])

    def is_done(self, gust):
        """The newest line about a gust decides."""
        tries = self.tries_of(gust)
        return bool(tries) and tries[-1]['valid'] == '1'

    def next(self):
        """The next gust to do. One that failed is tried again right away."""
        return next((gust for gust in self.gusts if not self.is_done(gust)), None)

    def attempt(self, gust):
        """1 for the first try, 2 for the second. A redo line isn't a try."""
        return 1 + sum(1 for t in self.tries_of(gust) if t['gust_number'])

    def note(self, planned_number, run_name, gust_number, reason):
        row = {'planned_number': planned_number, 'run_name': run_name, 'gust_number': gust_number,
               'valid': 1 if reason is None else 0, 'discard_reason': reason or ''}
        new = not os.path.exists(self.progress_file)
        with open(self.progress_file, 'a', newline='') as f:
            writer = csv.DictWriter(f, PROGRESS_COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow(row)
        row = {name: str(value) for name, value in row.items()}
        self.tries.setdefault(row['planned_number'], []).append(row)

    def redo(self, planned_number, reason):
        """A discard rule threw this gust out later, so put it back in line."""
        if reason not in DISCARD_REASONS:
            raise SettingWrong('%r is not one of the allowed reasons: %s'
                               % (reason, ', '.join(DISCARD_REASONS)))
        gust = next((g for g in self.gusts if g['planned_number'] == planned_number), None)
        if gust is None or not self.is_done(gust):
            raise SettingWrong("Gust %s isn't done, so there is nothing to redo." % planned_number)
        self.note(planned_number, '', '', reason)


    def redo_all(self, rows):
        """Put back every gust the analysis threw out. rows come from its fly_again.csv: run,
        gust_number and reason. Safe to do twice. Returns (put back, rows of another plan)."""
        place = {(t['run_name'], t['gust_number']): gust for gust in self.gusts
                 for t in self.tries_of(gust)[-1:]}
        known = {(t['run_name'], t['gust_number']) for tries in self.tries.values() for t in tries}
        put_back, strangers = [], 0
        for row in rows:
            gust = place.get((row['run'], row['gust_number']))
            if gust and self.is_done(gust):
                self.redo(gust['planned_number'], row['reason'])
                put_back.append(gust['planned_number'])
            strangers += (row['run'], row['gust_number']) not in known
        return put_back, strangers


class OneKind:
    """The same gusts again and again, for Phase 0. count is for each gust type.

    There is no plan file: if a session stops halfway, the program says how to go on.
    """

    def __init__(self, gust_types, count, seed, used_for, test='T1'):
        self.used_for, self.seed = used_for, seed
        self.gusts = [{'planned_number': n, 'block_number': (n - 1) // len(gust_types) + 1,
                       'test': test, 'gust_type': gust_types[(n - 1) % len(gust_types)],
                       'added_delay_ms': 0, 'spacing': 'main'}
                      for n in range(1, count * len(gust_types) + 1)]
        self.done, self.failed_tries = 0, 0
        # A GustPlan keeps the tries of earlier sessions here. This one is made fresh each time
        # and has no file, so no earlier session, and no other run.purpose, ever used its gusts.
        self.tries = {}

    def next(self):
        return self.gusts[self.done] if self.done < len(self.gusts) else None

    def attempt(self, gust):
        return self.failed_tries + 1

    def note(self, planned_number, run_name, gust_number, reason):
        if reason is None:
            self.done, self.failed_tries = self.done + 1, 0
        else:
            self.failed_tries += 1


def main(words=None):
    parser = argparse.ArgumentParser(description='Make or look at a gust plan. Nothing moves.')
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('make')
    make.add_argument('file')
    make.add_argument('--kind', choices=list(KINDS), default='main')
    make.add_argument('--blocks', type=int)
    make.add_argument('--seed', type=int)
    make.add_argument('--used-for', choices=['flight', 'rehearsal'], default='flight')
    commands.add_parser('show').add_argument('file')
    redo = commands.add_parser('redo')
    redo.add_argument('file')
    redo.add_argument('planned_number', type=int)
    redo.add_argument('reason')
    redo_all = commands.add_parser('redo_all')
    redo_all.add_argument('file')
    redo_all.add_argument('fly_again')
    args = parser.parse_args(words)
    if args.command == 'make':
        plan = GustPlan.create(args.file, make_plan(load(), args.kind, args.blocks, args.seed,
                                                    args.used_for))
    else:
        plan = GustPlan(args.file)
    if args.command == 'redo':
        plan.redo(args.planned_number, args.reason)
    if args.command == 'redo_all':
        with open(args.fly_again, newline='') as f:
            put_back, strangers = plan.redo_all(list(csv.DictReader(f)))
        print('Put back %d gusts.%s' % (len(put_back), ' %d in the list are not from this plan.'
                                        % strangers if strangers else ''))
    done = sum(plan.is_done(gust) for gust in plan.gusts)
    print('%s, for %s, seed %s: %d of %d gusts done' % (plan.kind, plan.used_for, plan.seed,
                                                        done, len(plan.gusts)))


if __name__ == '__main__':
    main()
