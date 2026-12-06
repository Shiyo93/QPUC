# Génère coup-fatal.xlsx depuis coup-fatal.csv ; lignes listées dans coup-fatal-doutes.txt en jaune
import csv, sys, os
from openpyxl import Workbook
from openpyxl.styles import PatternFill
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rows = [l.split(';', 2) for l in open(os.path.join(root, 'coup-fatal.csv'), encoding='utf-8-sig').read().splitlines() if l.strip()]
keys = []
for l in open(os.path.join(root, 'coup-fatal-doutes.txt'), encoding='utf-8'):
    l = l.rstrip('\n')
    if l and not l.startswith('#') and '|' in l:
        pp = l.split('|'); d, t = pp[:2]; motif = (pp[2] if len(pp) > 2 else '').lower()
        rep = any(w in motif for w in ('réponse', 'reponse', 'confirm', 'vérif', 'verif', 'omission', 'incert'))
        keys.append((d.strip(), t.strip().lower(), [0], rep))
wb = Workbook(); ws = wb.active; ws.title = 'Coup fatal'
yellow = PatternFill('solid', start_color='FFFF00', end_color='FFFF00')   # réponse incertaine
orange = PatternFill('solid', start_color='FCE4D6', end_color='FCE4D6')   # seulement le libellé reconstitué depuis la voix
ny = no = 0
nb = 0
for i, r in enumerate(rows, 1):
    ws.append(r)
    hit = False; rep = False
    for k in keys:
        if r[0] == k[0] and (k[1] in r[1].lower() or k[1] in r[2].lower()): hit = True; k[2][0] += 1; rep = rep or k[3]
    if hit:
        nb += 1
        if rep: ny += 1
        else: no += 1
        for c in ws[i]: c.fill = yellow if rep else orange
ws.column_dimensions['A'].width = 12; ws.column_dimensions['B'].width = 90; ws.column_dimensions['C'].width = 40
ws.freeze_panes = 'A1'
wb.save(os.path.join(root, 'coup-fatal.xlsx'))
print(len(rows), 'lignes,', ny, 'en jaune (réponse),', no, 'en orange clair (libellé)')
for k in keys:
    if not k[2][0]: print('SANS CORRESPONDANCE:', k[0], k[1])
