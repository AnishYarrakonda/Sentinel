"""Says what each check before takeoff means, and what to do if it fails.

It decides nothing. flight/flight.py does the checking and says what's wrong. This only finds
the right advice for its words. Words it doesn't know are shown as they are.
"""

import re

# (what the screen says when it's fine, words in the problem, what to do)
CHECKS = [
    ('Radio link', 'lost its radio link',
     'Turn the drone off and on. Check that the radio is plugged in.'),
    ('Readings arrive', 'is not sending readings|readings arrived',
     'Move the radio closer, with nothing in between. Then run the checks again.'),
    ('Our landing app answers', 'landing app',
     'Turn the drone off and on. If it still fails, our app has to go on the drone again.'),
    ('Battery is full enough', 'battery too low', 'Put in a charged battery.'),
    ('Not tipped over or locked', 'is locked|tipped over',
     'Set it flat on the floor, then turn it off and on.'),
    ('On its start spot', 'from its start spot', 'Pick it up and set it down on the spot.'),
    ('Pointing the right way', 'is turned', 'Turn its front, the antenna side, the right way.'),
    ('Sitting still', 'position is wandering',
     "Keep it still and don't touch the floor near it. Then run the checks again."),
    ('Lighthouse deck is on', 'Lighthouse deck',
     'Push the deck all the way on, then turn the drone off and on.'),
    ('Position tracking is steady', 'tracking is not steady|both base stations were gone',
     'Keep people and things out of the way between the base stations and the drone.'),
    ('Both base stations are heard', r'base station \d is heard only',
     'Then run the checks again.'),
    ('The usual flying settings', 'its controller|position estimator|position setting',
     'Turn the drone off and on. If it still fails, tell whoever works on the code.'),
    ('Clocks match', 'clock check', 'Run the checks again.'),
    ('This page is in view', 'page is not in view',
     'Keep this page open and visible. Close other Sentinel pages.'),
    ('Terminal is open', 'Terminal window', 'Close this app and start it again from Terminal.'),
]
REAL = ('Real flights are switched on', 'real flights are switched off',
        'After the review, a person sets real_flights_allowed to true under [drone_app] in '
        'shared/settings.toml. Until then you can connect and run the checks.')
# After one of these, flight.py can't look at the rest, so nothing else gets a tick.
STOPS_LOOKING = re.compile('lost its radio link|is not sending readings')


def explain(problems, real=False):
    """problems_before_takeoff() in, the list on the screen out."""
    rows, left = [], list(problems)
    for name, words, fix in CHECKS + [REAL] * real:
        mine = [p for p in left if re.search(words, p)]
        left = [p for p in left if p not in mine]
        rows += [{'name': name, 'ok': False, 'problem': tidy(p), 'fix': fix} for p in mine]
        if not mine:
            rows.append({'name': name, 'ok': True})
    rows += [{'name': tidy(p), 'ok': False, 'problem': tidy(p), 'fix': ''} for p in left]
    if any(STOPS_LOOKING.search(p) for p in problems):
        rows = [row for row in rows if not row['ok']]
    return rows


def tidy(problem):
    """Without the drone's name, because only one flies."""
    problem = re.sub(r'^(Pretend )?Drone \d: ', '', problem)
    return problem[:1].upper() + problem[1:]
