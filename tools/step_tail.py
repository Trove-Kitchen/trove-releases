"""Where a Maestro attempt stopped, without its arguments.

Usage: step_tail.py <private maestro log> <first line of this attempt>

Maestro prints each command as it runs ("Tap on ...", "Input text ...") with its arguments, which can
include typed text, so that log stays private. This prints only the command's verb from a fixed list
and its status word, for the last steps of one attempt, so a hang shows which kind of step it was on.
"""
import re
import sys

VERBS = [
    'Launch app', 'Stop app', 'Kill app', 'Clear state', 'Clear keychain', 'Tap on', 'Long press on',
    'Double tap on', 'Input text', 'Input random', 'Erase text', 'Assert that', 'Assert visible',
    'Assert not visible', 'Assert true', 'Wait for animation to end', 'Wait until', 'Extended wait until',
    'Scroll until', 'Scroll', 'Swipe', 'Run flow', 'Run script', 'Take screenshot', 'Start recording',
    'Stop recording', 'Hide keyboard', 'Press key', 'Back', 'Repeat', 'Open link', 'Set permissions',
    'Set location', 'Copy text', 'Paste text', 'Evaluate', 'Travel',
]
STATUS = ('COMPLETED', 'FAILED', 'SKIPPED', 'WARNED', 'RUNNING', 'PENDING')
ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


def main(path, start):
    steps = []
    with open(path, errors='replace') as f:
        for i, line in enumerate(f, 1):
            if i <= start:
                continue
            raw = ANSI.sub('', line).strip()
            lead = re.match(r'^[^A-Za-z]*', raw).group(0)
            text = raw[len(lead):]
            verb = next((v for v in sorted(VERBS, key=len, reverse=True) if text.startswith(v)), None)
            if not verb:
                continue
            status = next((s for s in STATUS if text.endswith(s)), None)
            if not status:
                status = 'COMPLETED' if '\u2705' in lead else 'FAILED' if '\u274c' in lead else 'no status'
            steps.append(f'{verb} [{status}]')
    if not steps:
        print('  steps: none recognised in the log')
        return
    tail = steps[-8:]
    print(f'  steps: {len(steps)} printed; the last {len(tail)}: ' + ' > '.join(tail))


if __name__ == '__main__':
    try:
        main(sys.argv[1], int(sys.argv[2]))
    except Exception as error:  # a diagnostic only
        print(f'  steps: unreadable ({type(error).__name__})')
