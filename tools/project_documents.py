"""Spec 003 R4 / NIN-30: one command from a project's facts (+ its Revit model) to its documents.

    python tools/project_documents.py <project> [--ks-reference <reference КС .pdf>]

Needs: data/<project>/merged_facts.json (tools/project_facts.py), and for the schedules and the КС the Revit export
data/<project>/documents/revit_*.tsv (tools/revit/export_for_documents.py through the Revit bridge).
Makes, in data/<project>/documents/:
  <project>_записка.docx (+ _източници.md)   the explanatory note: facts with sources, drafted prose marked
  <project>_спецификации.xlsx                door / window schedules from the model, checked against the drawings
  <project>_КС.xlsx                          the КС: positions of a reference КС, quantities by the agreed rules
  <project>_документи.md                     the report: what is drafted, what is missing, what disagrees
Stops (exit 10) only for what it cannot do itself: no facts yet, no Revit export, no reference КС for the positions.
Nothing is sent anywhere; nothing is written outside data/<project>/documents/.
"""
import argparse
import json
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
ENV = dict(os.environ, PYTHONIOENCODING='utf-8')


def run(*args):
    r = subprocess.run([PY, os.path.join(ROOT, 'tools', args[0])] + list(args[1:]), capture_output=True, text=True,
                       encoding='utf-8', env=ENV)
    return r.returncode, (r.stdout or '') + (r.stderr or '')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('project')
    ap.add_argument('--ks-reference', help='a reference КС (PDF) whose positions the КС follows (once; kept in ks_rules.json)')
    a = ap.parse_args()
    pdir = os.path.join(ROOT, 'data', a.project)
    ddir = os.path.join(pdir, 'documents')
    stops, made, L = [], [], []
    if not os.path.exists(os.path.join(pdir, 'merged_facts.json')):
        sys.exit(f'STOP no facts for {a.project}: run /project-facts first (tools/project_facts.py)')
    os.makedirs(ddir, exist_ok=True)

    # 1. the note
    code, out = run('note_docx.py', a.project)
    print('=== note\n' + out.strip())
    note = next((ln.split('-> ', 1)[1].strip() for ln in out.splitlines() if ln.startswith('-> ')), None)
    if code == 0 and note:
        made.append(note)
    else:
        stops.append('the note failed: ' + out.strip().splitlines()[-1] if out.strip() else 'the note failed')

    # 2. schedules + 3. КС: they need the Revit export
    has_revit = all(os.path.exists(os.path.join(ddir, f'revit_{n}.tsv')) for n in ('openings', 'walls', 'roofs'))
    if not has_revit:
        stops.append('no Revit export: open the project\'s model and run tools/revit/export_for_documents.py through the '
                     'Revit bridge (set PROJECT and DOC_TITLE), then rerun - schedules and КС need it')
    else:
        code, out = run('revit_schedules.py', a.project)
        print('=== schedules\n' + out.strip())
        if code == 0:
            made.append(out.strip().splitlines()[-1].split('-> ', 1)[-1])
        rules = os.path.join(ddir, 'ks_rules.json')
        if a.ks_reference:
            code, out = run('ks_rules.py', a.project, a.ks_reference)
            print('=== КС rules\n' + out.strip())
        if not os.path.exists(rules):
            stops.append('no КС positions yet: give a reference КС once (--ks-reference <КС.pdf>), then OK its rules '
                         '(ks_rules.md; answers in ks_rules_answers.json)')
        else:
            code, out = run('ks_measure.py', a.project)
            print('=== КС\n' + out.strip())
            if code == 0:
                made.append(out.strip().splitlines()[-1].split('-> ', 1)[-1])

    # 4. the report
    L = [f'# Documents: {a.project}', '']
    L += ['## Made', ''] + [f'- `{os.path.basename(m)}`' for m in made] + ['']
    side = os.path.join(ddir, f'{a.project}_записка_източници.md')
    if os.path.exists(side):
        chk = [ln for ln in open(side, encoding='utf-8').read().split('## Източници')[0].splitlines() if ln.startswith('- ')]
        L += ['## Note', '', 'Facts with their sources in `' + os.path.basename(side) + '`; every drafted paragraph is marked '
              '"[проект – моля проверете]".', ''] + (['To check:'] + chk if chk else ['Nothing to check.']) + ['']
    sj = os.path.join(ddir, 'revit_schedules.json')
    if has_revit and os.path.exists(sj):
        S = json.load(open(sj, encoding='utf-8'))
        L += ['## Schedules (model vs drawings)', '', '| | Drawings | Model (outer) | Difference |', '|---|---|---|---|']
        for t in S['totals']:
            d = (t['model_outer'] - t['schedule']) / t['schedule'] * 100 if t['schedule'] else 0
            L.append(f"| {'windows' if t['kind'] == 'window' else 'doors'} | {t['schedule']} | {t['model_outer']} | {d:+.1f} % |")
        L += ['', 'The model is the surveyed building: the design types are not in it, so the per-type split is approximate.', '']
    km = os.path.join(ddir, 'ks_measured.json')
    if has_revit and os.path.exists(km):
        K = json.load(open(km, encoding='utf-8'))['positions']
        meas = [p for p in K if p.get('measured') is not None]
        ok = [p for p in meas if p.get('diff_pct') is not None and abs(p['diff_pct']) <= 5]
        held = [p for p in K if 'on hold' in (p.get('what') or '')]
        off = [p for p in meas if p.get('diff_pct') is not None and abs(p['diff_pct']) > 5 and p not in held]
        L += ['## КС', '', f'{len(K)} positions: {len(meas)} measured ({len(ok)} within 5 % of the reference), '
              f'{len(K) - len(meas)} by hand (blue rows).', '']
        if off:
            L += ['More than 5 % from the reference:', '', '| № | Position | Ours | Reference | % | From |', '|---|---|---|---|---|---|']
            L += [f"| {p['no']} | {p['text'][:60]} | {p['measured']} | {p['qty']} | {p['diff_pct']:+.1f} | {p['measured_from'][:70]} |"
                  for p in off]
            L.append('')
        ask = [p for p in K if p['rule'].startswith('answer') and p.get('measured') is None]
        if ask:
            L += ['Questions for you (one answer per project, kept in ks_rules_answers.json as {"<№>": {"rule": "answer:<value>"}}):', '']
            L += [f"- {p['no']} {p['text'][:60]} ({p['unit']}): {p['what']}" for p in ask]
            L.append('')
        if held:
            L += ['On hold (the user, to look at later):', '']
            L += [f"- {p['no']} {p['text'][:60]}: ours {p.get('measured')}, reference {p['qty']}" for p in held]
            L.append('')
    if stops:
        L += ['## Open', ''] + [f'- {s}' for s in stops]
    open(os.path.join(ddir, f'{a.project}_документи.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    for s in stops:
        print('STOP', s)
    print('->', os.path.join(ddir, f'{a.project}_документи.md'))
    sys.exit(10 if stops else 0)


if __name__ == '__main__':
    main()
